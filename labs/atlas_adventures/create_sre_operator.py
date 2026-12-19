"""Create the SRE dashboard's demo DBA, alice ("Alice (DBA)"), in the SRE operator pool (Amazon Cognito).

  python3 create_sre_operator.py

Run by setup. Safe to run again. The password is the one the Code Editor stack generated
(SREPassword in the Event outputs), kept in Secrets Manager (sre-demo-operators). Self sign-up is
off in the pool: only an administrator creates operators. Every operator in the pool may approve
or reject Action Agent changes on the SRE dashboard, and is recorded as decided_by.
"""
import json
import os
import sys

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
POOL_ID = os.getenv("SRE_USER_POOL_ID", "")
SECRET = os.getenv("SRE_DEMO_OPERATORS_SECRET", "sre-demo-operators")
OPERATORS = {"alice": "Alice (DBA)"}

if not POOL_ID:
    sys.exit("SRE_USER_POOL_ID is not set: the Code Editor stack creates the SRE operator pool.")

idp = boto3.client("cognito-idp", region_name=REGION)
sm = boto3.client("secretsmanager", region_name=REGION)
try:
    passwords = json.loads(sm.get_secret_value(SecretId=SECRET)["SecretString"])
except sm.exceptions.ResourceNotFoundException:
    sys.exit(f"Secret {SECRET} not found: the Code Editor stack creates it (SREDemoOperator).")

for user, name in OPERATORS.items():
    if not passwords.get(user):
        sys.exit(f"No password for {user} in {SECRET}.")
    try:
        idp.admin_get_user(UserPoolId=POOL_ID, Username=user)
        idp.admin_update_user_attributes(UserPoolId=POOL_ID, Username=user,
                                         UserAttributes=[{"Name": "name", "Value": name}])
    except idp.exceptions.UserNotFoundException:
        idp.admin_create_user(UserPoolId=POOL_ID, Username=user, MessageAction="SUPPRESS",
                              UserAttributes=[{"Name": "name", "Value": name}])
    idp.admin_set_user_password(UserPoolId=POOL_ID, Username=user, Password=passwords[user], Permanent=True)
    print(f"SRE operator {user}: ready ({name})")
