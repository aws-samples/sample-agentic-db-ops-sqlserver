#!/bin/bash
# TravelHub database setup (schema, data, stored procedures).
# Setup only: this script does not start any load. Start and stop load from the
# Atlas console (Load Runner URL). Safe to re-run; each step is idempotent.

SECRET_ID="${DB_SECRET_ID:-dbops-infra-sqlserver-secret}"
REGION="${AWS_REGION:-us-west-2}"

echo "Retrieving database credentials..."
SECRET=$(aws secretsmanager get-secret-value --secret-id $SECRET_ID --region $REGION --query SecretString --output text)

DB_HOST=$(echo $SECRET | jq -r .host)
DB_USER=$(echo $SECRET | jq -r .username)
DB_PASS=$(echo $SECRET | jq -r .password)
DB_PORT=$(echo $SECRET | jq -r .port)

echo "Setting up TravelHub on $DB_HOST..."

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Check if TravelHub database exists
echo "Checking if TravelHub database exists..."
DB_EXISTS=$(python3 -c "
import pymssql
try:
    conn = pymssql.connect(server='$DB_HOST', user='$DB_USER', password='$DB_PASS', port=$DB_PORT, database='TravelHub')
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM Users')
    count = cursor.fetchone()[0]
    conn.close()
    print('yes' if count > 0 else 'no')
except:
    print('no')
" 2>/dev/null)

if [ "$DB_EXISTS" = "yes" ]; then
    echo "TravelHub database already exists with data. Skipping setup..."
else
    echo "Running schema setup (01_create_schema.sql)..."
    python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/01_create_schema.sql

    echo "Populating data (02_populate_data.sql)..."
    python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/02_populate_data.sql

    echo "Creating stored procedures (03_create_bad_procedures.sql)..."
    python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/03_create_bad_procedures.sql
fi

# Enrich TravelHub for the Atlas app search (idempotent, additive).
# Adds DisplayName/Tags, hotel Amenities, varied Activities, and real flight
# city names so the main-page text search (Destinations/Flights/Hotels/
# Activities) returns real, travel-app-like results. Safe to re-run.
echo "Checking TravelHub app-search enrichment..."
ENRICHED=$(python3 -c "
import pymssql
try:
    conn = pymssql.connect(server='$DB_HOST', user='$DB_USER', password='$DB_PASS', port=$DB_PORT, database='TravelHub')
    cursor = conn.cursor()
    cursor.execute(\"SELECT CASE WHEN COL_LENGTH('dbo.Destinations','Tags') IS NOT NULL AND EXISTS (SELECT 1 FROM Destinations WHERE Tags IS NOT NULL) THEN 'yes' ELSE 'no' END\")
    print(cursor.fetchone()[0])
    conn.close()
except:
    print('no')
" 2>/dev/null)

if [ "$ENRICHED" = "yes" ]; then
    echo "TravelHub already enriched for app search. Skipping..."
else
    echo "Enriching TravelHub for app search (05_enrich_for_app_search.sql)..."
    python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/05_enrich_for_app_search.sql
fi

# Create/refresh the app search stored procedures (idempotent CREATE OR ALTER).
echo "Creating app search stored procedures (06_app_search_procedures.sql)..."
python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/06_app_search_procedures.sql

# FareSearch API demo objects: FlightSchedule, SeatInventory (~6.2M rows),
# IX_SeatInventory_Flight_Departure, and the baseline usp_GetSeatMap,
# usp_FindSeatsByFlight, usp_HoldSeat. Idempotent; skips the data load if present.
echo "Creating FareSearch objects (07_faresearch_schema.sql)..."
python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/07_faresearch_schema.sql

# Ship the FareSearch releases that introduce the anti-patterns (4.12, 4.13,
# 4.16) as SQL Server Agent jobs, so the buggy procedures are already live when
# participants start traffic. Safe to re-run.
echo "Shipping FareSearch releases 4.12, 4.13, 4.16 (release_faresearch.py)..."
AWS_REGION="$REGION" DB_SECRET_ID="$SECRET_ID" python3 $SCRIPT_DIR/release_faresearch.py

# App search enhancements (Flights.CabinClass, Hotels guest/room columns, refreshed
# search procedures) and the Cars table + usp_App_SearchCars. Both are idempotent.
echo "Applying app search enhancements (08_app_search_enhancements.sql)..."
python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/08_app_search_enhancements.sql

echo "Creating Cars data and search procedure (09_cars.sql)..."
python3 $SCRIPT_DIR/run_sql_file.py $SCRIPT_DIR/load_generator/travelhub/09_cars.sql

# The least-privilege SQL login the Action Agent runs as (object-level permissions only)
echo "Creating the Action Agent's SQL login (dbops_action_agent)..."
python3 $SCRIPT_DIR/../pattern2/create_agent_login.py || echo "   Login not created, so the Action Agent is not deployed. Rerun labs/pattern2/create_agent_login.py, then labs/pattern2/deploy_action_agent.sh."

# The Action Agent (Lab 1) on AgentCore Runtime, registered as a remote agent in the
# sql-server-dbops Agent Space so AWS Ops Agent can hand it fixes (Lab 2).
echo "Deploying the Action Agent (dbops_action_agent) and registering it with the Agent Space..."
ACTION_AGENT_DEPLOY="$SCRIPT_DIR/../pattern2/deploy_action_agent.sh"
chmod 755 "$ACTION_AGENT_DEPLOY"
if id participant >/dev/null 2>&1; then
  sudo -u participant -H bash "$ACTION_AGENT_DEPLOY" || echo "   Action Agent deploy failed; rerun labs/pattern2/deploy_action_agent.sh."
else
  bash "$ACTION_AGENT_DEPLOY" || echo "   Action Agent deploy failed; rerun labs/pattern2/deploy_action_agent.sh."
fi

echo "TravelHub setup complete. Start load from the Atlas console."
