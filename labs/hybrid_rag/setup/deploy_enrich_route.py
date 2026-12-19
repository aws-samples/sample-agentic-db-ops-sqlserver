#!/usr/bin/env python3
"""Deploy the Atlas enrichment route: POST /enrich on the private embedding API -> Lambda -> Claude.

SQL Server sends one stay's description and reviews; the Lambda asks Claude on Amazon Bedrock for
tags from a fixed list, each with the phrase it came from, and returns {"tags": [...]}. The prompt
and the tag list live in the Lambda: the caller sends text only.

  Lambda       atlas-enrich-tags (no VPC needed: it calls only Amazon Bedrock)
  IAM role     atlas-enrich-lambda-role (workshop stack): bedrock:InvokeModel on one Claude model only
  API          bedrock-embedding-api: POST /enrich, same VPC-only resource policy as /embed

Run by atlas_adventures/setup_travelai.sh at environment start.
Usage:  python3 deploy_enrich_route.py      (safe to run again)
"""
import io
import json
import os
import sys
import time
import zipfile

import boto3

REGION = os.environ.get("AWS_REGION", "us-west-2")
PROFILE = os.environ.get("ENRICH_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
API_NAME, STAGE, FN, ROLE = "bedrock-embedding-api", "prod", "atlas-enrich-tags", "atlas-enrich-lambda-role"
HERE = os.path.dirname(os.path.abspath(__file__))

acct = boto3.client("sts").get_caller_identity()["Account"]
iam, lam = boto3.client("iam"), boto3.client("lambda", region_name=REGION)
apigw, ec2 = boto3.client("apigateway", region_name=REGION), boto3.client("ec2", region_name=REGION)

HANDLER = '''
import json, os, re
import boto3

bedrock = boto3.client("bedrock-runtime")
TAGS = ["family_rooms", "near_beach", "oceanfront_balcony", "sea_view_terrace", "calm_swimming",
        "plunge_pool", "quiet", "adults_only", "dogs_welcome", "bedrooms"]
SYSTEM = ("You tag travel stays. Read the text and return JSON only: "
          '{"tags": [{"tag": one of ' + json.dumps(TAGS) + ', "source": "description" or "review", '
          '"phrase": the exact words from the text that show it, "value": a number for bedrooms, else null}]}. '
          "Copy each phrase word for word. Tag only what the text says. "
          "bedrooms only when a sentence gives the number. No tag is better than a guess.")

def handler(event, context):
    try:
        b = json.loads(event.get("body") or "{}")
        text = {"description": str(b.get("description", ""))[:2000], "reviews": [str(r)[:1000] for r in b.get("reviews", [])][:10]}
        r = bedrock.converse(modelId=os.environ["MODEL_ID"], system=[{"text": SYSTEM}],
                             messages=[{"role": "user", "content": [{"text": json.dumps(text)}]}],
                             inferenceConfig={"maxTokens": 800, "temperature": 0})
        out = "".join(c.get("text", "") for c in r["output"]["message"]["content"])
        m = re.search(r"\\{.*\\}", out, re.S)
        tags = [t for t in (json.loads(m.group(0)).get("tags", []) if m else []) if t.get("tag") in TAGS]
        return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"tags": tags})}
    except Exception as e:
        return {"statusCode": 500, "body": json.dumps({"error": type(e).__name__ + ": " + str(e)[:300]})}
'''

# The role is created by the workshop stack (static/dbops-code-editor.yaml); setup only passes it to Lambda.
try:
    iam.get_role(RoleName=ROLE)
except iam.exceptions.NoSuchEntityException:
    sys.exit(f"Role {ROLE} not found: the workshop stack creates it.")
print(f"1. Role {ROLE}")

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("lambda_function.py", HANDLER)
cfg = dict(Role=f"arn:aws:iam::{acct}:role/{ROLE}", Handler="lambda_function.handler", Timeout=60, MemorySize=256,
           Environment={"Variables": {"MODEL_ID": PROFILE}})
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
    except lam.exceptions.InvalidParameterValueException:
        time.sleep(10)
lam.get_waiter("function_active_v2").wait(FunctionName=FN)
lam.get_waiter("function_updated_v2").wait(FunctionName=FN)
print(f"2. Lambda {FN}")

api = next(a for p in apigw.get_paginator("get_rest_apis").paginate() for a in p["items"] if a["name"] == API_NAME)
api_id = api["id"]
res = apigw.get_resources(restApiId=api_id)["items"]
root = next(r["id"] for r in res if r["path"] == "/")
rid = next((r["id"] for r in res if r.get("pathPart") == "enrich"), None) or \
    apigw.create_resource(restApiId=api_id, parentId=root, pathPart="enrich")["id"]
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
                   SourceArn=f"arn:aws:execute-api:{REGION}:{acct}:{api_id}/*/POST/enrich")
for attempt in range(8):        # API Gateway allows few deployments per minute; setup deploys three routes
    try:
        apigw.create_deployment(restApiId=api_id, stageName=STAGE)
        break
    except apigw.exceptions.TooManyRequestsException:
        time.sleep(15)
dns = ec2.describe_vpc_endpoints(VpcEndpointIds=[api["endpointConfiguration"]["vpcEndpointIds"][0]])["VpcEndpoints"][0]["DnsEntries"][0]["DnsName"]
url = f"https://{dns}/{STAGE}/enrich"
print(f"3. API {api_id}: POST /enrich (private, VPC-only) -> {url}")

# SQL Server: one database scoped credential named after the route URL. The header only names the
# private API; the API's resource policy limits callers to the VPC.
sys.path.insert(0, os.path.join(HERE, ".."))
from common import sql  # noqa: E402
sql(f"""IF NOT EXISTS (SELECT 1 FROM sys.database_scoped_credentials WHERE name = N'{url}')
        CREATE DATABASE SCOPED CREDENTIAL [{url}] WITH IDENTITY = 'HTTPEndpointHeaders', SECRET = '{{"x-apigw-api-id":"{api_id}"}}';""")
print(f"4. SQL Server credential for {url}")
