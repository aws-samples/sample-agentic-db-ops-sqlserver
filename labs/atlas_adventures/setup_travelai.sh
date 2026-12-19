#!/bin/bash
# TravelAI setup for Lab 3 (Agentic Hybrid RAG), run once when the Code Editor
# instance boots. Each step is idempotent, so the script is safe to re-run:
#   1. Check that SQL Server's external REST endpoint is enabled (the infra
#      stack's parameter group turns it on).
#   2. Create the TravelAI database and seed data, if it is not there yet.
#   3. Create the search procedures used by the Atlas Adventures site.
#   4. Deploy the embedding proxy and register it with CREATE EXTERNAL MODEL.
#   5. Embed every destination and document chunk, then create the vector index.
#   6. Create usp_HybridSearch for the Atlas Agentic Search page.
#   7. Create the Lab 3 retrievers (fuzzy, full-text, vector), and the Atlas main-page
#      Destinations search that fuses all three (08_app_destination_search.sql).
#   8. Build the travel knowledge graph in Neptune (participants rebuild it in 1.3).
#   9. Create Kai's guardrails and AgentCore Memory, then deploy Agent Kai (Pattern 3, Layer 4) to
#      AgentCore Runtime as agent_kai (agentcore/deploy_kai.sh).
# Log: /var/log/travelai-setup.log

set -u
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
LAB2_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
HYBRID_DIR="$LAB2_DIR/pattern4"   # Pattern 4: hybrid search
KAI_DIR="$LAB2_DIR/pattern3"       # Pattern 3: Agent Kai
# Lab 2 scripts import each other by name across the two pattern folders and shared/, so put all
# three on Python's path (a .pth file in site-packages). Safe to write again.
SITE_DIR="$(python3.11 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
mkdir -p "$SITE_DIR" && printf '%s\n' "$LAB2_DIR/shared" "$KAI_DIR" "$HYBRID_DIR" > "$SITE_DIR/atlas_lab2.pth" \
  && echo "Lab 2 folders on the Python path ($SITE_DIR/atlas_lab2.pth)"
TRAVELAI="$SCRIPT_DIR/load_generator/travelai"
PY=python3.11
if [ -z "${AWS_REGION:-}" ]; then
  TOKEN=$(curl -s -X PUT http://169.254.169.254/latest/api/token -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
  AWS_REGION=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/placement/region)
fi
export AWS_REGION
export DB_SECRET_ID="${DB_SECRET_ID:-dbops-infra-sqlserver-secret}"

# Python packages are installed asynchronously by the SSM document.
for i in $(seq 1 60); do
  $PY -c "import pymssql, boto3" 2>/dev/null && break
  echo "Waiting for pymssql and boto3 ($i)..."; sleep 20
done

# Run one query against master and print the first column of the first row.
query() {
  $PY - "$1" <<'EOF'
import sys, json, os, boto3, pymssql
s = json.loads(boto3.client("secretsmanager", region_name=os.environ["AWS_REGION"])
               .get_secret_value(SecretId=os.environ["DB_SECRET_ID"])["SecretString"])
try:
    c = pymssql.connect(server=s["host"], user=s["username"], password=s["password"],
                        port=int(s["port"]), login_timeout=15)
    cur = c.cursor(); cur.execute(sys.argv[1]); r = cur.fetchone()
    print(r[0] if r else "")
except Exception as e:
    print(f"ERROR {e}")
EOF
}
run_sql() { echo "== $1"; $PY "$SCRIPT_DIR/run_sql_file.py" "$1" || { echo "FAILED: $1"; exit 1; }; }

echo "Waiting for SQL Server..."
for i in $(seq 1 60); do
  [ "$(query 'SELECT 1')" = "1" ] && break
  echo "  attempt $i"; sleep 20
done

echo "1. External REST endpoint"
REST=$(query "SELECT CAST(value_in_use AS int) FROM sys.configurations WHERE name = 'external rest endpoint enabled'")
echo "   value_in_use = $REST"
if [ "$REST" != "1" ]; then
  echo "FAILED: external rest endpoint enabled is not 1. Check the RDS parameter group."
  exit 1
fi

echo "2. TravelAI database"
ROWS=$(query "IF DB_ID('TravelAI') IS NULL SELECT 0 ELSE SELECT COUNT(*) FROM TravelAI.dbo.Destinations")
if [ "$ROWS" = "0" ] || [[ "$ROWS" == ERROR* ]]; then
  run_sql "$TRAVELAI/01_create_database.sql"
else
  echo "   TravelAI exists with $ROWS destinations. Skipping."
fi

echo "3. Search procedures"
run_sql "$TRAVELAI/02_create_search_procedures.sql"

echo "4. Embedding proxy"
(cd "$SCRIPT_DIR" && $PY "$TRAVELAI/03_deploy_embedding_proxy.py") || { echo "FAILED: embedding proxy"; exit 1; }

echo "5. Embeddings and vector index"
MISSING=$(query "SELECT (SELECT COUNT(*) FROM TravelAI.dbo.Destinations WHERE description_vector IS NULL) + (SELECT COUNT(*) FROM TravelAI.dbo.DocumentChunks WHERE content_vector IS NULL)")
if [ "$MISSING" != "0" ]; then
  run_sql "$TRAVELAI/04_populate_vectors.sql"
  run_sql "$TRAVELAI/05_create_vector_index.sql"
else
  echo "   All vectors present."
  [ "$(query "SELECT COUNT(*) FROM TravelAI.sys.indexes WHERE name = 'IX_Destinations_Vector'")" = "1" ] \
    || run_sql "$TRAVELAI/05_create_vector_index.sql"
fi

echo "6. Hybrid search procedure for the Agentic Search page"
run_sql "$TRAVELAI/07_create_hybrid_search.sql"

echo "7. Lab 3 retrievers"
run_sql "$HYBRID_DIR/sql/retrievers.sql"
$PY "$SCRIPT_DIR/run_sql_file.py" "$HYBRID_DIR/setup/search_requests.sql" || echo "   Search requests table not created; Search history fills in after sql/seed_bob_trip.sql."

echo "7b. Atlas Destinations search (fuzzy + full-text + vector, fused with RRF)"
run_sql "$TRAVELAI/08_app_destination_search.sql"

echo "8. Travel knowledge graph"
# The graph reads TravelHub flights and cars, which setup_travelhub.sh loads in parallel.
for i in $(seq 1 90); do
  [ "$(query "SELECT CASE WHEN OBJECT_ID('TravelHub.dbo.Cars') IS NOT NULL AND EXISTS (SELECT 1 FROM TravelHub.dbo.Cars) AND EXISTS (SELECT 1 FROM TravelHub.dbo.Flights WHERE OriginCity = N'London') THEN 1 ELSE 0 END")" = "1" ] && break
  echo "   Waiting for TravelHub flights and cars ($i)..."; sleep 20
done
if [ -z "${NEPTUNE_ENDPOINT:-}" ]; then
  NEPTUNE_ENDPOINT=$(grep -E '^(export )?NEPTUNE_ENDPOINT=' /etc/environment | tail -1 | sed -E 's/^(export )?NEPTUNE_ENDPOINT=//')
  export NEPTUNE_ENDPOINT
fi
(cd "$HYBRID_DIR" && $PY build_graph.py) || echo "   Graph build failed; participants build it in 1.3."

echo "8b. Pattern 4 routes for SQL Server: POST /graph (Neptune) and POST /enrich (Claude)"
# Both are routes on the private embedding API, with SQL Server credentials. Roles and the
# graph Lambda's security group come from the workshop stack.
(cd "$HYBRID_DIR" && $PY setup/deploy_graph_route.py) || echo "   Graph route failed; rerun setup/deploy_graph_route.py."
(cd "$HYBRID_DIR" && $PY setup/deploy_enrich_route.py) || echo "   Enrichment route failed; rerun setup/deploy_enrich_route.py."

echo "9. Agent Kai on AgentCore Runtime"
# Kai's traces need CloudWatch Transaction Search, set once per account. Without it the
# AgentCore console shows "Observability has not been enabled". Same two commands as
# Lab 2's Enable X-Ray observability step; both are safe to repeat.
aws logs put-resource-policy --region "$AWS_REGION" --policy-name XRaySpansLogGroupPolicy \
  --policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"xray.amazonaws.com"},"Action":["logs:PutLogEvents","logs:CreateLogStream"],"Resource":"*"}]}' \
  >/dev/null && aws xray update-trace-segment-destination --region "$AWS_REGION" --destination CloudWatchLogs >/dev/null \
  && echo "   Transaction Search enabled (X-Ray -> CloudWatch Logs)" \
  || echo "   Transaction Search not enabled; Lab 2 Deploy agents enables it."
# Kai's least-privilege SQL login (schema-level read access), created before Kai is deployed
# Fails closed: without this login, Kai is not deployed (it never falls back to the admin login).
if python3.11 "$KAI_DIR/create_kai_login.py"; then KAI_LOGIN_OK=1; else
  KAI_LOGIN_OK=0
  echo "   ERROR: Kai login not created, so Kai is not deployed. Fix the cause above, then run"
  echo "   pattern3/create_kai_login.py and agentcore/deploy_kai.sh."
fi
# Kai's safety guardrail: created now, off until the participant turns it on in agent_kai.py
if id participant >/dev/null 2>&1; then
  sudo -u participant -H env AWS_REGION="$AWS_REGION" python3.11 "$KAI_DIR/create_safety_guardrail.py" || echo "   Safety guardrail not created; rerun create_safety_guardrail.py."
else
  python3.11 "$KAI_DIR/create_safety_guardrail.py" || echo "   Safety guardrail not created; rerun create_safety_guardrail.py."
fi
# Pattern 3 Kai (kai_layers.py): the input guardrail and the grounding check its layers apply, and
# the AgentCore Memory that keeps its Layer 4 conversations. All three are safe to create again.
for script in create_layer_guardrails.py create_kai_memory.py; do
  if id participant >/dev/null 2>&1; then
    sudo -u participant -H env AWS_REGION="$AWS_REGION" python3.11 "$KAI_DIR/$script" || echo "   $script failed; rerun it."
  else
    python3.11 "$KAI_DIR/$script" || echo "   $script failed; rerun it."
  fi
done
# The Atlas site's Kai runs Pattern 3's Layer 4 with the travel graph. KAI_LAYER= (empty) deploys
# agent_kai.py on its own (with main.py) instead.
KAI_LAYER="${KAI_LAYER-4}"
chmod 755 "$KAI_DIR/agentcore/deploy_kai.sh"
if [ "$KAI_LOGIN_OK" != "1" ]; then
  echo "   Kai not deployed: its least-privilege login is missing (see the error above)."
elif id participant >/dev/null 2>&1; then
  sudo -u participant -H env AWS_REGION="$AWS_REGION" KAI_LAYER="$KAI_LAYER" bash "$KAI_DIR/agentcore/deploy_kai.sh" || echo "   Kai deploy failed; rerun agentcore/deploy_kai.sh."
else
  KAI_LAYER="$KAI_LAYER" bash "$KAI_DIR/agentcore/deploy_kai.sh" || echo "   Kai deploy failed; rerun agentcore/deploy_kai.sh."
fi

echo "10. Atlas demo travelers (Amazon Cognito sign-in for the chat)"
# The Code Editor stack creates the Atlas traveler pool and puts its ID in /etc/environment
if [ -z "${ATLAS_USER_POOL_ID:-}" ] && [ -f /etc/environment ]; then
  ATLAS_USER_POOL_ID=$(grep -E "^(export )?ATLAS_USER_POOL_ID=" /etc/environment | tail -1 | sed -E "s/^(export )?ATLAS_USER_POOL_ID=//")
fi
if [ -n "${ATLAS_USER_POOL_ID:-}" ]; then
  ATLAS_USER_POOL_ID="$ATLAS_USER_POOL_ID" python3.11 "$SCRIPT_DIR/create_demo_travelers.py" \
    || echo "   Demo travelers not created; rerun atlas_adventures/create_demo_travelers.py."
else
  echo "   No Atlas traveler pool on this stack: the chat stays closed until one exists."
fi

echo "11. SRE dashboard DBA (Amazon Cognito sign-in for Approve and Reject)"
# The Code Editor stack creates the SRE operator pool and puts its ID in /etc/environment
if [ -z "${SRE_USER_POOL_ID:-}" ] && [ -f /etc/environment ]; then
  SRE_USER_POOL_ID=$(grep -E "^(export )?SRE_USER_POOL_ID=" /etc/environment | tail -1 | sed -E "s/^(export )?SRE_USER_POOL_ID=//")
fi
if [ -n "${SRE_USER_POOL_ID:-}" ]; then
  SRE_USER_POOL_ID="$SRE_USER_POOL_ID" python3.11 "$SCRIPT_DIR/create_sre_operator.py" \
    || echo "   DBA alice not created; rerun atlas_adventures/create_sre_operator.py."
else
  echo "   No SRE operator pool on this stack: Approve and Reject on the SRE dashboard stay off."
fi

echo "TravelAI setup complete."
