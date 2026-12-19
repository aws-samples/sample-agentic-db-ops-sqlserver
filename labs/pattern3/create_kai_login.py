"""Create the least-privilege SQL login Agent Kai runs as, and store it in Secrets Manager.

  python3 create_kai_login.py          create the login and its permissions
  python3 create_kai_login.py --show   list what the login can do

Kai only reads, so its permissions are schema-level:
  TravelAI   SELECT and EXECUTE on the dbo schema (the catalog and the search procedures),
             plus the embedding endpoint, model and credential the vector search calls
  TravelAI   INSERT on dbo.SearchRequests, to save the trip request a traveler agrees in the Atlas chat
             (granted here if the table exists, and by sql/seed_bob_trip.sql when it creates it)
  TravelHub  SELECT on the dbo schema, DENY on dbo.Users (personal data)
  TravelHub  INSERT and SELECT on dbo.AgentAnswerAudit, which setup creates for it
  TravelHub  EXECUTE on dbo.usp_App_SearchFlights, the one procedure find_flights runs
It has no other write access, no database role and no server role. Safe to run again.
"""
import json
import os
import re
import secrets
import string
import sys

import boto3
import pymssql

REGION = os.getenv("AWS_REGION", "us-west-2")
ADMIN_SECRET_ID = os.getenv("DB_SECRET_ID", "dbops-infra-sqlserver-secret")
KAI_SECRET_NAME = "dbops-infra-sqlserver-secret-kai"  # matches the labs' secret IAM scope
LOGIN = "dbops_kai_agent"

sm = boto3.client("secretsmanager", region_name=REGION)
admin = json.loads(sm.get_secret_value(SecretId=ADMIN_SECRET_ID)["SecretString"])


def connect(database):
    return pymssql.connect(server=admin["host"], port=int(admin["port"]), user=admin["username"],
                           password=admin["password"], database=database, autocommit=True)


if "--show" in sys.argv[1:]:
    for database in ("TravelAI", "TravelHub"):
        cur = connect(database).cursor()
        cur.execute("""
            SELECT dp.state_desc, dp.permission_name, dp.class_desc,
                   CASE dp.class WHEN 0 THEN DB_NAME() WHEN 3 THEN SCHEMA_NAME(dp.major_id)
                                 WHEN 1 THEN OBJECT_SCHEMA_NAME(dp.major_id) + '.' + OBJECT_NAME(dp.major_id)
                                 ELSE CAST(dp.major_id AS VARCHAR(20)) END AS target
            FROM sys.database_permissions dp
            JOIN sys.database_principals p ON p.principal_id = dp.grantee_principal_id
            WHERE p.name = %s AND dp.permission_name <> 'CONNECT'
            ORDER BY dp.class, target, dp.permission_name""", (LOGIN,))
        print(f"\n{database}\n{'STATE':<8}{'PERMISSION':<30}{'ON':<10}TARGET")
        for state, perm, cls, target in cur.fetchall():
            print(f"{state:<8}{perm:<30}{cls:<10}{target}")
        cur.execute("""SELECT r.name FROM sys.database_role_members m
                       JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
                       JOIN sys.database_principals u ON u.principal_id = m.member_principal_id
                       WHERE u.name = %s""", (LOGIN,))
        print("Database roles:", ", ".join(r[0] for r in cur.fetchall()) or "none")
    sys.exit(0)

try:
    stored = json.loads(sm.get_secret_value(SecretId=KAI_SECRET_NAME)["SecretString"])
    password = stored["password"]
    exists = True
except sm.exceptions.ResourceNotFoundException:
    stored = None
    alphabet = string.ascii_letters + string.digits
    password = "Aa1" + "".join(secrets.choice(alphabet) for _ in range(29))
    exists = False
secret = {"engine": "sqlserver", "host": admin["host"], "port": admin["port"], "username": LOGIN,
          "password": password}
if exists and stored == secret:
    pass                                    # already current: nothing to write
elif exists:
    sm.put_secret_value(SecretId=KAI_SECRET_NAME, SecretString=json.dumps(secret))
else:
    sm.create_secret(Name=KAI_SECRET_NAME, SecretString=json.dumps(secret),
                     Description="Least-privilege, read-mostly SQL login used by Agent Kai")

cur = connect("master").cursor()
cur.execute("SELECT 1 FROM sys.server_principals WHERE name = %s", (LOGIN,))
quoted = password.replace("'", "''")
if cur.fetchone():
    cur.execute(f"ALTER LOGIN [{LOGIN}] WITH PASSWORD = '{quoted}'")
else:
    cur.execute(f"CREATE LOGIN [{LOGIN}] WITH PASSWORD = '{quoted}', CHECK_POLICY = OFF")


def user_in(database):
    c = connect(database).cursor()
    c.execute("SELECT 1 FROM sys.database_principals WHERE name = %s", (LOGIN,))
    if not c.fetchone():
        c.execute(f"CREATE USER [{LOGIN}] FOR LOGIN [{LOGIN}]")
    return c


# TravelAI: read the catalog, run the search procedures (which call the embedding model)
cur = user_in("TravelAI")
cur.execute(f"GRANT SELECT, EXECUTE ON SCHEMA::dbo TO [{LOGIN}]")
# AI_GENERATE_EMBEDDINGS needs the endpoint, the external model and its credential
cur.execute(f"GRANT EXECUTE ANY EXTERNAL ENDPOINT TO [{LOGIN}]")
cur.execute(f"GRANT EXECUTE ON EXTERNAL MODEL::bedrock_embed TO [{LOGIN}]")
cur.execute("SELECT name FROM sys.database_scoped_credentials")
for (credential,) in cur.fetchall():
    cur.execute("GRANT REFERENCES ON DATABASE SCOPED CREDENTIAL::[" + credential.replace("]", "]]") + f"] TO [{LOGIN}]")
# The Atlas chat saves the request the traveler agrees (kai_intent.py): one table, INSERT only
cur.execute(f"IF OBJECT_ID('dbo.SearchRequests') IS NOT NULL GRANT INSERT ON OBJECT::dbo.SearchRequests TO [{LOGIN}]")
# Saved Trips in the Atlas chat: whose request it is (NULL for the lab's own, from prepare_request.py)
cur.execute("IF OBJECT_ID('dbo.SearchRequests') IS NOT NULL AND COL_LENGTH('dbo.SearchRequests', 'traveler_id') IS NULL "
            "ALTER TABLE dbo.SearchRequests ADD traveler_id NVARCHAR(128) NULL")

# TravelHub: read flights, cars, hotels and bookings, never the users' personal data
cur = user_in("TravelHub")
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent_kai.py")).read()
cur.execute(re.search(r'AUDIT_DDL = """(.*?)"""', src, re.S).group(1))
cur.execute(f"GRANT SELECT ON SCHEMA::dbo TO [{LOGIN}]")
cur.execute(f"DENY SELECT ON OBJECT::dbo.Users TO [{LOGIN}]")
cur.execute(f"GRANT INSERT, SELECT ON OBJECT::dbo.AgentAnswerAudit TO [{LOGIN}]")
# find_flights runs this procedure, so it needs EXECUTE on it and nothing else
cur.execute(f"GRANT EXECUTE ON OBJECT::dbo.usp_App_SearchFlights TO [{LOGIN}]")
print(f"{LOGIN} ready. Credentials in secret {KAI_SECRET_NAME}")
