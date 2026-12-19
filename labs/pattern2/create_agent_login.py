"""Create the least-privilege SQL login the Action Agent runs as, and store it in Secrets Manager.

  python3 create_agent_login.py          create the login and its permissions
  python3 create_agent_login.py --show   list what the login can do

The deployed Action Agent connects as dbops_action_agent, not as the instance's admin login.
It gets object-level permissions only:
  - ALTER on the three FareSearch procedures, so CREATE OR ALTER PROCEDURE works on them and
    on nothing else (no CREATE PROCEDURE, so it cannot add new procedures)
  - ALTER and SELECT on dbo.SeatInventory, for CREATE INDEX and UPDATE STATISTICS
  - VIEW DEFINITION on the dbo schema and VIEW DATABASE STATE, for its read-only checks
It has no other table access and no server role. Safe to run again: it resets the login's
password to the one in the secret.
"""
import json
import os
import secrets
import string

import boto3
import pymssql

REGION = os.getenv("AWS_REGION", "us-west-2")
ADMIN_SECRET_ID = os.getenv("DB_SECRET_ID", "dbops-infra-sqlserver-secret")
AGENT_SECRET_NAME = "dbops-infra-sqlserver-secret-action-agent"  # matches the labs' secret IAM scope
LOGIN = "dbops_action_agent"
DATABASE = "TravelHub"
PROCEDURES = ["dbo.usp_GetSeatMap", "dbo.usp_FindSeatsByFlight", "dbo.usp_HoldSeat"]
TABLES = ["dbo.SeatInventory"]

import sys

sm = boto3.client("secretsmanager", region_name=REGION)
admin = json.loads(sm.get_secret_value(SecretId=ADMIN_SECRET_ID)["SecretString"])

if "--show" in sys.argv[1:]:
    conn = pymssql.connect(server=admin["host"], port=int(admin["port"]), user=admin["username"],
                           password=admin["password"], database=DATABASE)
    cur = conn.cursor()
    cur.execute("""
        SELECT dp.permission_name, dp.state_desc, dp.class_desc,
               CASE dp.class WHEN 0 THEN DB_NAME()
                             WHEN 3 THEN SCHEMA_NAME(dp.major_id)
                             ELSE OBJECT_SCHEMA_NAME(dp.major_id) + '.' + OBJECT_NAME(dp.major_id) END AS target
        FROM sys.database_permissions dp
        JOIN sys.database_principals p ON p.principal_id = dp.grantee_principal_id
        WHERE p.name = %s AND dp.permission_name <> 'CONNECT'
        ORDER BY dp.class, target, dp.permission_name""", (LOGIN,))
    print(f"{'PERMISSION':<20} {'STATE':<6} {'ON':<17} TARGET")
    for perm, state, cls, target in cur.fetchall():
        print(f"{perm:<20} {state:<6} {cls:<17} {target}")
    cur.execute("""SELECT r.name FROM sys.database_role_members m
                   JOIN sys.database_principals r ON r.principal_id = m.role_principal_id
                   JOIN sys.database_principals u ON u.principal_id = m.member_principal_id
                   WHERE u.name = %s""", (LOGIN,))
    print("Database roles:", ", ".join(r[0] for r in cur.fetchall()) or "none")
    cur.execute("""SELECT r.name FROM sys.server_role_members m
                   JOIN sys.server_principals r ON r.principal_id = m.role_principal_id
                   JOIN sys.server_principals u ON u.principal_id = m.member_principal_id
                   WHERE u.name = %s""", (LOGIN,))
    print("Server roles:  ", ", ".join(r[0] for r in cur.fetchall()) or "none")
    sys.exit(0)

try:
    password = json.loads(sm.get_secret_value(SecretId=AGENT_SECRET_NAME)["SecretString"])["password"]
    exists = True
except sm.exceptions.ResourceNotFoundException:
    alphabet = string.ascii_letters + string.digits
    password = "Aa1" + "".join(secrets.choice(alphabet) for _ in range(29))
    exists = False

secret = {"engine": "sqlserver", "host": admin["host"], "port": admin["port"], "username": LOGIN,
          "password": password, "dbname": DATABASE}
if exists:
    sm.put_secret_value(SecretId=AGENT_SECRET_NAME, SecretString=json.dumps(secret))
else:
    sm.create_secret(Name=AGENT_SECRET_NAME, SecretString=json.dumps(secret),
                     Description="Least-privilege SQL login used by the Action Agent")


def run(conn, sql, *args):
    cur = conn.cursor()
    cur.execute(sql, args or None)
    conn.commit()


master = pymssql.connect(server=admin["host"], port=int(admin["port"]), user=admin["username"],
                         password=admin["password"], database="master", autocommit=True)
cur = master.cursor()
cur.execute("SELECT 1 FROM sys.server_principals WHERE name = %s", (LOGIN,))
quoted = password.replace("'", "''")
if cur.fetchone():
    cur.execute(f"ALTER LOGIN [{LOGIN}] WITH PASSWORD = '{quoted}'")
else:
    cur.execute(f"CREATE LOGIN [{LOGIN}] WITH PASSWORD = '{quoted}', CHECK_POLICY = OFF")
master.close()

db = pymssql.connect(server=admin["host"], port=int(admin["port"]), user=admin["username"],
                     password=admin["password"], database=DATABASE, autocommit=True)
cur = db.cursor()
cur.execute("SELECT 1 FROM sys.database_principals WHERE name = %s", (LOGIN,))
if not cur.fetchone():
    cur.execute(f"CREATE USER [{LOGIN}] FOR LOGIN [{LOGIN}]")
cur.execute(f"GRANT VIEW DATABASE STATE TO [{LOGIN}]")
cur.execute(f"GRANT VIEW DEFINITION ON SCHEMA::dbo TO [{LOGIN}]")
for p in PROCEDURES:
    cur.execute(f"IF OBJECT_ID('{p}', 'P') IS NOT NULL GRANT ALTER ON OBJECT::{p} TO [{LOGIN}]")
for t in TABLES:
    cur.execute(f"IF OBJECT_ID('{t}', 'U') IS NOT NULL GRANT ALTER, SELECT ON OBJECT::{t} TO [{LOGIN}]")
db.close()
print(f"{LOGIN} ready. Credentials in secret {AGENT_SECRET_NAME}")
