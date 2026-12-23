import os

DB_INSTANCE_ID = os.getenv('DB_INSTANCE_ID', 'dbops-infra-sqlserver')
DB_SECRET_ID = os.getenv('DB_SECRET_ID', 'dbops-infra-sqlserver-secret')
# apply_procedure_fix, the one tool that changes the database, connects only as the
# least-privilege login dbops_action_agent (labs/pattern2/create_agent_login.py), never as admin.
REMEDIATION_DB_SECRET_ID = os.getenv('REMEDIATION_DB_SECRET_ID', 'dbops-infra-sqlserver-secret-action-agent')
AWS_REGION = os.getenv('AWS_REGION_NAME', os.getenv('AWS_REGION', 'us-east-1'))
SNS_TOPIC_NAME = os.getenv('SNS_TOPIC_NAME', 'sqlserver-database-alerts')
