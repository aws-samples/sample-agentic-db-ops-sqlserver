#!/usr/bin/env python3
"""Deploy the Atlas graph route: POST /graph on the private embedding API -> Lambda -> Neptune.

SQL Server cannot sign SigV4 requests, so it calls the PRIVATE API Gateway API that already serves
/embed (reachable only from the VPC). The Lambda signs each Neptune request with its own IAM role,
which may only read (neptune-db:ReadDataViaQuery). It runs one fixed query (setup/graph_query.py)
from three parameters; it never runs SPARQL sent by the caller.

  Lambda       atlas-graph-search, in Neptune's subnets, security group atlas-graph-lambda:
               no inbound rules, outbound only TCP 8182 to the VPC
  IAM role     atlas-graph-lambda-role (workshop stack): neptune-db:ReadDataViaQuery only
  API          bedrock-embedding-api: POST /graph, same VPC-only resource policy as /embed
  SQL Server   database scoped credential for <vpce>/prod/graph (header x-apigw-api-id)

Run by atlas_adventures/setup_travelai.sh at environment start.
Usage:  python3 deploy_graph_route.py      (safe to run again)
"""
import io
import json
import os
import sys
import time
import zipfile

import boto3

REGION = os.environ.get("AWS_REGION", "us-west-2")
CLUSTER = os.environ.get("NEPTUNE_CLUSTER_ID", "dbops-infra-neptune")
API_NAME, STAGE, FN, ROLE, SG = "bedrock-embedding-api", "prod", "atlas-graph-search", "atlas-graph-lambda-role", "atlas-graph-lambda"
HERE = os.path.dirname(os.path.abspath(__file__))
INFRA = os.environ.get("INFRA_STACK_NAME", "dbops-infra")

acct = boto3.client("sts").get_caller_identity()["Account"]
iam, lam = boto3.client("iam"), boto3.client("lambda", region_name=REGION)
apigw, ec2 = boto3.client("apigateway", region_name=REGION), boto3.client("ec2", region_name=REGION)
nep = boto3.client("neptune", region_name=REGION)
cfn = boto3.client("cloudformation", region_name=REGION)

HANDLER = '''
import json, os, urllib.parse, urllib.request
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
import graph_query

URL = "https://" + os.environ["NEPTUNE_ENDPOINT"] + ":8182/sparql"
session = boto3.Session()

def handler(event, context):
    try:
        b = json.loads(event.get("body") or "{}")
        month = int(b.get("month", 0))
        if not b.get("flight_from") or not 1 <= month <= 12:
            return {"statusCode": 400, "body": json.dumps({"error": "flight_from and month (1-12) are required"})}
        data = "query=" + urllib.parse.quote(graph_query.build(b["flight_from"], month, b.get("near", "")))
        req = AWSRequest(method="POST", url=URL, data=data,
                         headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/sparql-results+json"})
        SigV4Auth(session.get_credentials().get_frozen_credentials(), "neptune-db", os.environ["AWS_REGION"]).add_auth(req)
        with urllib.request.urlopen(urllib.request.Request(URL, data=data.encode(), headers=dict(req.headers)), timeout=20) as r:
            rows = graph_query.rank(json.loads(r.read())["results"]["bindings"])
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"rows": rows})}
    except Exception as e:
        return {"statusCode": 500, "body": json.dumps({"error": type(e).__name__ + ": " + str(e)[:300]})}
'''

cluster = nep.describe_db_clusters(DBClusterIdentifier=CLUSTER)["DBClusters"][0]
vpc = ec2.describe_security_groups(GroupIds=[cluster["VpcSecurityGroups"][0]["VpcSecurityGroupId"]])["SecurityGroups"][0]["VpcId"]
cidr = ec2.describe_vpcs(VpcIds=[vpc])["Vpcs"][0]["CidrBlock"]
subnets = [s["SubnetIdentifier"] for s in nep.describe_db_subnet_groups(DBSubnetGroupName=cluster["DBSubnetGroup"])["DBSubnetGroups"][0]["Subnets"]]
print(f"1. Neptune {cluster['Endpoint']} · VPC {vpc} ({cidr}) · subnets {', '.join(subnets)}")

# Security group (created by the workshop stack): no inbound rules, outbound only TCP 8182 inside the VPC
exports = {e["Name"]: e["Value"] for p in cfn.get_paginator("list_exports").paginate() for e in p["Exports"]}
sg = exports.get(f"{INFRA}-GraphLambdaSecurityGroup")
if not sg:   # environments built before the stack had it
    sgs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [SG]}, {"Name": "vpc-id", "Values": [vpc]}])["SecurityGroups"]
    sg = sgs[0]["GroupId"] if sgs else sys.exit(f"Security group {INFRA}-GraphLambdaSecurityGroup not found: the workshop stack creates it.")
print(f"2. Security group {sg}")

# The role is created by the workshop stack (static/dbops-code-editor.yaml); setup only passes it to Lambda.
try:
    iam.get_role(RoleName=ROLE)
except iam.exceptions.NoSuchEntityException:
    sys.exit(f"Role {ROLE} not found: the workshop stack creates it.")
role_arn = f"arn:aws:iam::{acct}:role/{ROLE}"
print(f"3. Role {ROLE}")

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("lambda_function.py", HANDLER)
    z.write(os.path.join(HERE, "graph_query.py"), "graph_query.py")
cfg = dict(Role=role_arn, Handler="lambda_function.handler", Timeout=30, MemorySize=256,
           Environment={"Variables": {"NEPTUNE_ENDPOINT": cluster["Endpoint"]}},
           VpcConfig={"SubnetIds": subnets, "SecurityGroupIds": [sg]})
for attempt in range(6):
    try:
        try:
            lam.create_function(FunctionName=FN, Runtime="python3.12", Code={"ZipFile": buf.getvalue()}, **cfg)
        except lam.exceptions.ResourceConflictException:
            lam.get_waiter("function_updated_v2").wait(FunctionName=FN)
            lam.update_function_code(FunctionName=FN, ZipFile=buf.getvalue())
            lam.get_waiter("function_updated_v2").wait(FunctionName=FN)
            lam.update_function_configuration(FunctionName=FN, **cfg)
        break
    except lam.exceptions.InvalidParameterValueException:   # a new role or ENI permission is not ready for a few seconds
        time.sleep(10)
lam.get_waiter("function_active_v2").wait(FunctionName=FN)
lam.get_waiter("function_updated_v2").wait(FunctionName=FN)
print(f"4. Lambda {FN}")

api = next(a for p in apigw.get_paginator("get_rest_apis").paginate() for a in p["items"] if a["name"] == API_NAME)
api_id = api["id"]
res = apigw.get_resources(restApiId=api_id)["items"]
root = next(r["id"] for r in res if r["path"] == "/")
rid = next((r["id"] for r in res if r.get("pathPart") == "graph"), None) or \
    apigw.create_resource(restApiId=api_id, parentId=root, pathPart="graph")["id"]
try:
    apigw.put_method(restApiId=api_id, resourceId=rid, httpMethod="POST", authorizationType="NONE")
except apigw.exceptions.ConflictException:
    pass
apigw.put_integration(restApiId=api_id, resourceId=rid, httpMethod="POST", type="AWS_PROXY", integrationHttpMethod="POST",
                      uri=f"arn:aws:apigateway:{REGION}:lambda:path/2015-03-31/functions/arn:aws:lambda:{REGION}:{acct}:function:{FN}/invocations")
try:
    lam.remove_permission(FunctionName=FN, StatementId="apigateway-invoke")
except lam.exceptions.ResourceNotFoundException:
    pass
lam.add_permission(FunctionName=FN, StatementId="apigateway-invoke", Action="lambda:InvokeFunction", Principal="apigateway.amazonaws.com",
                   SourceArn=f"arn:aws:execute-api:{REGION}:{acct}:{api_id}/*/POST/graph")
for attempt in range(8):        # API Gateway allows few deployments per minute; setup deploys three routes
    try:
        apigw.create_deployment(restApiId=api_id, stageName=STAGE)
        break
    except apigw.exceptions.TooManyRequestsException:
        time.sleep(15)
vpce = api["endpointConfiguration"]["vpcEndpointIds"][0]
dns = ec2.describe_vpc_endpoints(VpcEndpointIds=[vpce])["VpcEndpoints"][0]["DnsEntries"][0]["DnsName"]
url = f"https://{dns}/{STAGE}/graph"
print(f"5. API {api_id}: POST /graph (private, VPC-only) -> {url}")

# SQL Server: one database scoped credential named after the route URL. The header only names the
# private API; the API's resource policy limits callers to the VPC.
sys.path.insert(0, os.path.join(HERE, ".."))
from common import sql  # noqa: E402
sql(f"""IF NOT EXISTS (SELECT 1 FROM sys.database_scoped_credentials WHERE name = N'{url}')
        CREATE DATABASE SCOPED CREDENTIAL [{url}] WITH IDENTITY = 'HTTPEndpointHeaders', SECRET = '{{"x-apigw-api-id":"{api_id}"}}';""")
print(f"6. SQL Server credential for {url}")
