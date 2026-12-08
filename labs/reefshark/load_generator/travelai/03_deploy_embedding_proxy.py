#!/usr/bin/env python3
"""
Deploy the Bedrock Embedding Proxy (Lambda + API Gateway).
This creates the serverless translation layer that allows SQL Server
to call Bedrock via CREATE EXTERNAL MODEL + AI_GENERATE_EMBEDDINGS.

The API is PRIVATE: it is reachable only through an execute-api interface VPC
endpoint in the RDS instance's VPC, and its resource
policy denies every caller outside that VPC. The script exits with an error if
that VPC endpoint does not exist; it never falls back to a public API.

Usage:
    python3 03_deploy_embedding_proxy.py

Environment:
    AWS_REGION       Region to deploy to (default us-west-2)
    DB_INSTANCE_ID   RDS instance whose VPC is allowed to call the API
                     (default dbops-infra-sqlserver)
"""
import boto3
import json
import os
import secrets
import string
import sys
import time
import zipfile
import tempfile

region = os.environ.get('AWS_REGION', 'us-west-2')
account_id = boto3.client('sts').get_caller_identity()['Account']

print("Deploying Bedrock Embedding Proxy...")
print(f"  Region: {region}")
print(f"  Account: {account_id}")

iam = boto3.client('iam')
lam = boto3.client('lambda', region_name=region)
apigw = boto3.client('apigateway', region_name=region)
ec2 = boto3.client('ec2', region_name=region)
rds = boto3.client('rds', region_name=region)

# Step 0: Find the VPC and the execute-api VPC endpoint (required for a PRIVATE API)
print("\n0. Checking VPC and execute-api VPC endpoint...")
DB_INSTANCE_ID = os.getenv('DB_INSTANCE_ID', 'dbops-infra-sqlserver')
vpc_id = rds.describe_db_instances(DBInstanceIdentifier=DB_INSTANCE_ID)['DBInstances'][0]['DBSubnetGroup']['VpcId']
print(f"   RDS instance {DB_INSTANCE_ID} VPC: {vpc_id}")

vpces = ec2.describe_vpc_endpoints(Filters=[
    {'Name': 'service-name', 'Values': [f'com.amazonaws.{region}.execute-api']},
    {'Name': 'vpc-id', 'Values': [vpc_id]},
])['VpcEndpoints']
vpces = [v for v in vpces if v.get('State') == 'available' and v.get('VpcEndpointType') == 'Interface']
# Private DNS is not required: the invoke URL below uses the endpoint-specific
# hostname, so public execute-api hostnames keep resolving normally in the VPC.
vpce_ids = [v['VpcEndpointId'] for v in vpces]
if not vpce_ids:
    reason = "none found"
    print(f"\nERROR: no usable execute-api interface VPC endpoint in {vpc_id} ({reason}).", file=sys.stderr)
    print(f"  The embedding proxy is a PRIVATE API Gateway API. It needs an interface VPC endpoint for\n"
          f"  com.amazonaws.{region}.execute-api in {vpc_id}, and a security\n"
          f"  group that allows inbound HTTPS (443) from the RDS instance. Create it, then re-run.\n"
          f"  This script will not create a public (REGIONAL) API as a fallback.", file=sys.stderr)
    sys.exit(1)
print(f"   execute-api VPC endpoint(s): {', '.join(vpce_ids)}")



# Step 1: IAM role. In the workshop, CloudFormation creates bedrock-embedding-lambda-role
# (Titan embeddings + its own log group). Create it only when missing, for example in your
# own account.
ROLE_NAME = 'bedrock-embedding-lambda-role'
print("\n1. Checking IAM role...")
try:
    role = iam.get_role(RoleName=ROLE_NAME)
    print(f"   Using existing role {ROLE_NAME}")
except iam.exceptions.NoSuchEntityException:
    role = iam.create_role(
        RoleName=ROLE_NAME,
        AssumeRolePolicyDocument=json.dumps({
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]
        })
    )
    iam.put_role_policy(RoleName=ROLE_NAME, PolicyName='BedrockAccess', PolicyDocument=json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "bedrock:InvokeModel",
             "Resource": f"arn:aws:bedrock:{region}::foundation-model/amazon.titan-embed-text-v2:0"},
            {"Effect": "Allow", "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": f"arn:aws:logs:{region}:{account_id}:log-group:/aws/lambda/bedrock-embedding-proxy*"}
        ]
    }))
    print(f"   Role created: {role['Role']['Arn']}")
    time.sleep(10)  # Wait for role propagation

role_arn = f"arn:aws:iam::{account_id}:role/{ROLE_NAME}"

# Step 2: Create Lambda Function
FUNCTION_NAME = 'bedrock-embedding-proxy'
print("\n2. Creating Lambda function...")

lambda_code = '''
import json
import os
import boto3

bedrock = boto3.client('bedrock-runtime', region_name=os.environ['AWS_REGION'])

def lambda_handler(event, context):
    try:
        body = json.loads(event.get('body', '{}'))
        input_text = body.get('input', body.get('inputText', ''))
        if isinstance(input_text, list):
            input_text = input_text[0]
        dimensions = body.get('dimensions', 1024)
        
        response = bedrock.invoke_model(
            modelId='amazon.titan-embed-text-v2:0',
            contentType='application/json',
            accept='application/json',
            body=json.dumps({'inputText': input_text[:8000], 'dimensions': dimensions})
        )
        
        result = json.loads(response['body'].read())
        embedding = result['embedding']
        
        return {
            'statusCode': 200,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({
                'object': 'list',
                'data': [{'object': 'embedding', 'embedding': embedding, 'index': 0}],
                'model': 'amazon.titan-embed-text-v2',
                'usage': {'prompt_tokens': len(input_text.split()), 'total_tokens': len(input_text.split())}
            })
        }
    except Exception as e:
        return {
            'statusCode': 500,
            'headers': {'Content-Type': 'application/json'},
            'body': json.dumps({'error': {'message': str(e), 'type': 'server_error'}})
        }
'''

# Create zip
with tempfile.NamedTemporaryFile(suffix='.zip', delete=False) as tmp:
    zip_path = tmp.name
    with zipfile.ZipFile(zip_path, 'w') as zf:
        zf.writestr('lambda_function.py', lambda_code)

with open(zip_path, 'rb') as f:
    zip_bytes = f.read()

try:
    lam.create_function(
        FunctionName=FUNCTION_NAME, Runtime='python3.12',
        Role=role_arn, Handler='lambda_function.lambda_handler',
        Code={'ZipFile': zip_bytes}, Timeout=30, MemorySize=256
    )
    print(f"   Function created: {FUNCTION_NAME}")
except lam.exceptions.ResourceConflictException:
    # Re-run: each Lambda update must finish before the next one starts.
    lam.get_waiter('function_updated_v2').wait(FunctionName=FUNCTION_NAME)
    lam.update_function_code(FunctionName=FUNCTION_NAME, ZipFile=zip_bytes)
    lam.get_waiter('function_updated_v2').wait(FunctionName=FUNCTION_NAME)
    lam.update_function_configuration(FunctionName=FUNCTION_NAME, Handler='lambda_function.lambda_handler')
    print(f"   Function updated: {FUNCTION_NAME}")

lam.get_waiter('function_active_v2').wait(FunctionName=FUNCTION_NAME)
lam.get_waiter('function_updated_v2').wait(FunctionName=FUNCTION_NAME)

# Step 3: Create API Gateway (PRIVATE, restricted to the RDS VPC)
print("\n3. Creating API Gateway (private)...")
API_NAME = 'bedrock-embedding-api'
STAGE = 'prod'
api_policy = json.dumps({
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow", "Principal": "*", "Action": "execute-api:Invoke", "Resource": "execute-api:/*"},
        {"Effect": "Deny", "Principal": "*", "Action": "execute-api:Invoke", "Resource": "execute-api:/*",
         "Condition": {"StringNotEquals": {"aws:SourceVpc": vpc_id}}}
    ]
})

existing = [a for p in apigw.get_paginator('get_rest_apis').paginate() for a in p['items'] if a['name'] == API_NAME]

if existing:
    api_id = existing[0]['id']
    print(f"   API already exists: {api_id}")
    ops = [{'op': 'replace', 'path': '/policy', 'value': api_policy}]
    types = existing[0].get('endpointConfiguration', {}).get('types', [])
    if types != ['PRIVATE']:
        # An earlier version of this script created a public REGIONAL API; convert it.
        ops.append({'op': 'add', 'path': '/endpointConfiguration/types/PRIVATE'})
        for t in types:
            ops.append({'op': 'remove', 'path': f'/endpointConfiguration/types/{t}'})
        print(f"   Converting endpoint type {types} -> ['PRIVATE']")
    apigw.update_rest_api(restApiId=api_id, patchOperations=ops)
else:
    api = apigw.create_rest_api(
        name=API_NAME,
        endpointConfiguration={'types': ['PRIVATE'], 'vpcEndpointIds': vpce_ids},
        policy=api_policy,
    )
    api_id = api['id']
    print(f"   API created: {api_id}")

# Get root resource
resources = apigw.get_resources(restApiId=api_id)['items']
root_id = [r for r in resources if r['path'] == '/'][0]['id']

# Create /embed resource if not exists
embed_resources = [r for r in resources if r.get('pathPart') == 'embed']
if embed_resources:
    resource_id = embed_resources[0]['id']
else:
    resource = apigw.create_resource(restApiId=api_id, parentId=root_id, pathPart='embed')
    resource_id = resource['id']

# Create POST method. SQL Server's CREATE EXTERNAL MODEL cannot sign SigV4 requests,
# so access control is network-level: the API is PRIVATE and its resource policy
# denies every caller outside the RDS VPC.
METHOD_AUTH = 'NONE'
try:
    apigw.put_method(restApiId=api_id, resourceId=resource_id, httpMethod='POST', authorizationType=METHOD_AUTH)
except apigw.exceptions.ConflictException:
    pass

# Create Lambda integration
lambda_uri = f"arn:aws:apigateway:{region}:lambda:path/2015-03-31/functions/arn:aws:lambda:{region}:{account_id}:function:{FUNCTION_NAME}/invocations"
try:
    apigw.put_integration(restApiId=api_id, resourceId=resource_id, httpMethod='POST', type='AWS_PROXY', integrationHttpMethod='POST', uri=lambda_uri)
except apigw.exceptions.ConflictException:
    pass

# Allow only this API's POST /embed to invoke the function
try:
    lam.remove_permission(FunctionName=FUNCTION_NAME, StatementId='apigateway-invoke')
except lam.exceptions.ResourceNotFoundException:
    pass
lam.add_permission(
    FunctionName=FUNCTION_NAME, StatementId='apigateway-invoke', Action='lambda:InvokeFunction',
    Principal='apigateway.amazonaws.com',
    SourceArn=f"arn:aws:execute-api:{region}:{account_id}:{api_id}/*/POST/embed",
)

# Deploy (also publishes the resource policy)
apigw.create_deployment(restApiId=api_id, stageName=STAGE)

# Endpoint-specific invoke URL (https://<api-id>-<vpce-id>.execute-api...): resolves to the
# VPC endpoint and works without private DNS. Reachable only from inside the VPC.
endpoint = f"https://{api_id}-{vpce_ids[0]}.execute-api.{region}.amazonaws.com/{STAGE}/embed"
print(f"\n   Endpoint (VPC-only): {endpoint}")

# Step 4: Save endpoint for SQL scripts
env_file = '/tmp/embedding_endpoint.txt'
with open(env_file, 'w') as f:
    f.write(endpoint)

print("   Embedding proxy deployed.")

# Wait until the new hostname resolves in the VPC before SQL Server looks it up.
# Windows caches a failed lookup for about 15 minutes, so an early query from
# SQL Server would keep failing long after DNS is ready.
import socket
host = f"{api_id}-{vpce_ids[0]}.execute-api.{region}.amazonaws.com"
print("\n   Waiting for the endpoint hostname to resolve in the VPC...")
for attempt in range(60):
    try:
        socket.getaddrinfo(host, 443)
        print("   Hostname resolves. Waiting 60 seconds more for DNS to settle...")
        time.sleep(60)
        break
    except socket.gaierror:
        time.sleep(10)
else:
    print(f"ERROR: {host} did not resolve after 10 minutes.", file=sys.stderr)
    sys.exit(1)

# Step 5: Register External Model in SQL Server
print("\n5. Registering external model in SQL Server...")
import pymssql

sm = boto3.client('secretsmanager', region_name=region)
creds = json.loads(sm.get_secret_value(SecretId='dbops-infra-sqlserver-secret')['SecretString'])
conn = pymssql.connect(server=creds['host'], user=creds['username'], password=creds['password'], port=int(creds['port']), database='TravelAI')
conn.autocommit(True)
cur = conn.cursor()

# Create master key if not exists, with a random password that is never printed or stored.
# SQL Server also protects the key with the service master key, so the password is not
# needed for later use of database scoped credentials.
def random_master_key_password():
    symbols = '!#%^*-_'
    chars = [secrets.choice(string.ascii_uppercase), secrets.choice(string.ascii_lowercase),
             secrets.choice(string.digits), secrets.choice(symbols)]
    chars += list(secrets.token_urlsafe(24))
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)

cur.execute(
    "IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##') "
    f"CREATE MASTER KEY ENCRYPTION BY PASSWORD = N'{random_master_key_password()}'"
)

# Drop existing if re-running
try:
    cur.execute("DROP EXTERNAL MODEL bedrock_embed")
except:
    pass
try:
    cur.execute(f"DROP DATABASE SCOPED CREDENTIAL [{endpoint}]")
except:
    pass

# Create credential
cur.execute(f"""
CREATE DATABASE SCOPED CREDENTIAL [{endpoint}]
WITH IDENTITY = 'HTTPEndpointHeaders',
     SECRET = '{{"x-api-key":"none"}}'
""")

# Create external model
cur.execute(f"""
CREATE EXTERNAL MODEL bedrock_embed
WITH (
    LOCATION = '{endpoint}',
    API_FORMAT = 'OpenAI',
    MODEL_TYPE = EMBEDDINGS,
    MODEL = 'amazon.titan-embed-text-v2',
    CREDENTIAL = [{endpoint}]
)
""")
print("   External model 'bedrock_embed' registered")

# Test. Retry for up to 20 minutes in case SQL Server's host cached a failed lookup.
print("   Testing an embedding from SQL Server...")
deadline = time.time() + 20 * 60
while True:
    try:
        cur.execute("SELECT DATALENGTH(AI_GENERATE_EMBEDDINGS(N'test embedding' USE MODEL bedrock_embed))")
        row = cur.fetchone()
        print(f"   Test embedding: {row[0]} bytes")
        break
    except pymssql.Error as e:
        if '0x80072ee7' not in str(e) or time.time() > deadline:
            raise
        left = int((deadline - time.time()) / 60)
        print(f"   SQL Server cannot resolve the endpoint yet (DNS cache). Retrying in 60 seconds, up to {left} more minutes...")
        time.sleep(60)
conn.close()

print(f"\n{'='*60}")
print(f"ALL DONE! Pipeline ready.")
print(f"  Endpoint: {endpoint}")
print(f"  Model: bedrock_embed")
print(f"\nNext: python3.11 run_sql_file.py load_generator/travelai/04_populate_vectors.sql")
print(f"{'='*60}")
