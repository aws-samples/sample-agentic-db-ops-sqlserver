"""Create the Atlas site's demo travelers, bob and alice, in the Atlas traveler pool (Amazon Cognito).

  python3 create_demo_travelers.py

Run by setup. Safe to run again: existing travelers keep their passwords. Each password is
generated here and kept in Secrets Manager (atlas-demo-travelers), where the Atlas backend reads
it for the "Sign in as Bob / Alice" buttons. Self sign-up is off in the pool: only an
administrator creates travelers.
"""
import json
import os
import secrets
import string
import sys

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
POOL_ID = os.getenv("ATLAS_USER_POOL_ID", "")
SECRET = os.getenv("ATLAS_DEMO_TRAVELERS_SECRET", "atlas-demo-travelers")
TRAVELERS = {"bob": "Bob, planning a family beach trip", "alice": "Alice, planning a city break"}

if not POOL_ID:
    sys.exit("ATLAS_USER_POOL_ID is not set: the Code Editor stack creates the Atlas traveler pool.")

idp = boto3.client("cognito-idp", region_name=REGION)
sm = boto3.client("secretsmanager", region_name=REGION)

try:
    passwords = json.loads(sm.get_secret_value(SecretId=SECRET)["SecretString"])
    exists = True
except sm.exceptions.ResourceNotFoundException:
    passwords, exists = {}, False


def new_password():
    # Meets the pool's policy: upper, lower, digit and symbol, 24 characters
    body = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
    return "Aa1!" + body


for user, about in TRAVELERS.items():
    password = passwords.get(user) or new_password()
    passwords[user] = password
    try:
        idp.admin_get_user(UserPoolId=POOL_ID, Username=user)
    except idp.exceptions.UserNotFoundException:
        idp.admin_create_user(UserPoolId=POOL_ID, Username=user, MessageAction="SUPPRESS",
                              UserAttributes=[{"Name": "name", "Value": about.split(",")[0]}])
    idp.admin_set_user_password(UserPoolId=POOL_ID, Username=user, Password=password, Permanent=True)
    print(f"Traveler {user}: ready ({about})")

if exists:
    sm.put_secret_value(SecretId=SECRET, SecretString=json.dumps(passwords))
else:
    sm.create_secret(Name=SECRET, SecretString=json.dumps(passwords),
                     Description="Passwords of the Atlas site's demo travelers (Amazon Cognito)")
print(f"Passwords in secret {SECRET}")
