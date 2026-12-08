#!/bin/bash
# deploy.sh - Deploy all 5 SQL Server agents to AgentCore Runtime with the
# AgentCore CLI v1 (npm package @aws/agentcore).
#
# What it does:
#   1. Creates (or reuses) one AgentCore CLI project that holds the 5 runtimes
#      and the shared memory resource.
#   2. Copies the agent code, config/ and tools/ into each runtime directory.
#   3. Writes the pre-provisioned execution role (AGENTCORE_ROLE_ARN), VPC
#      settings and environment variables into agentcore/agentcore.json.
#   4. Runs `agentcore build` and `agentcore deploy`.
#   5. Reads the memory ID and runtime ARNs from `agentcore status --json`,
#      wires them into the agents' environment variables, and redeploys when
#      they changed (the supervisor needs the four sub-agent ARNs).
#
# This script lives in deployment/agentcore/. Repo-root assets (.env, .venv,
# db-engines/) are two levels up, via ROOT_DIR.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# (Test for the files first: a failed `source` can abort a non-interactive bash 3.2 shell.)
# shellcheck disable=SC1091
[ -f "$ROOT_DIR/.env" ] && source "$ROOT_DIR/.env"
# shellcheck disable=SC1091
[ -f "$ROOT_DIR/.venv/bin/activate" ] && source "$ROOT_DIR/.venv/bin/activate"

# ─────────────────────────────────────────────────────────────────
# Region resolution (single source of truth)
# Use AWS_REGION from .env; fall back to AWS_DEFAULT_REGION or us-east-1.
# Export BOTH so the agentcore CLI, AWS CLI, and boto3 all agree — otherwise
# the CLI can silently fall back to the profile default and deploy to the
# wrong region (e.g. subnet "not found" because it lives in another region).
# ─────────────────────────────────────────────────────────────────
AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_REGION
export AWS_DEFAULT_REGION="$AWS_REGION"
echo "🌎 Using region: $AWS_REGION"
echo ""

SQL_SERVER_DIR="$ROOT_DIR/db-engines/sql-server"

# ─────────────────────────────────────────────────────────────────
# Pre-flight checks
# ─────────────────────────────────────────────────────────────────
for tool in agentcore jq node uv python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "❌ '$tool' is not installed or not on PATH."
        if [ "$tool" = "agentcore" ]; then
            echo "   Install the AgentCore CLI v1 with: npm install -g @aws/agentcore"
        fi
        exit 1
    fi
done

CLI_VERSION=$(agentcore --version 2>/dev/null | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)
if [ -z "$CLI_VERSION" ] || [ "${CLI_VERSION%%.*}" -lt 1 ]; then
    echo "❌ AgentCore CLI v1 is required (found: '${CLI_VERSION:-none}')."
    echo "   Install it with: npm install -g @aws/agentcore"
    echo "   If 'agentcore --version' fails, an older Python 'agentcore' command is shadowing the npm one;"
    echo "   run 'pip uninstall bedrock-agentcore-starter-toolkit' and open a new terminal."
    exit 1
fi
echo "🧰 AgentCore CLI version: $CLI_VERSION"

# Model for all agents: BEDROCK_MODEL_ID from .env, else the default in config/settings.py
BEDROCK_MODEL_ID=$(cd "$SQL_SERVER_DIR" && python3 -c "from config.settings import LLM_MODEL; print(LLM_MODEL)")
echo "🤖 Using model: $BEDROCK_MODEL_ID"

if [[ "${AGENTCORE_ROLE_ARN:-}" != arn:aws:iam::* ]]; then
    echo "❌ AGENTCORE_ROLE_ARN is not set to a role ARN (got: '${AGENTCORE_ROLE_ARN:-}')"
    echo "   Set it in .env to the RoleArn output of the stack built from templates/agentcore-role.yaml"
    exit 1
fi
for var in SUBNET1 SECURITY_GROUP_ID DB_INSTANCE_ID DB_SECRET_ID SNS_TOPIC_NAME; do
    if [ -z "${!var:-}" ]; then
        echo "❌ $var is not set. Add it to .env (see deployment/agentcore/README.md, step 4)."
        exit 1
    fi
done
DB_NAME="${DB_NAME:-TravelHub}"

# ─────────────────────────────────────────────────────────────────
# Project layout
# The CLI project is generated outside the repo because it holds account-specific
# deployment state. Override the parent directory with AGENTCORE_PROJECT_PARENT.
# ─────────────────────────────────────────────────────────────────
PROJECT_NAME="dbopsAgents"
PROJECT_PARENT="${AGENTCORE_PROJECT_PARENT:-$HOME}"
PROJECT_DIR="$PROJECT_PARENT/$PROJECT_NAME"
MEMORY_NAME="dbops_shared_memory"
SUB_AGENTS=(database_health_agent query_performance_agent security_audit_agent data_lifecycle_agent)
ALL_AGENTS=("${SUB_AGENTS[@]}" supervisor_agent)

echo "📁 Project directory: $PROJECT_DIR"
if [ ! -f "$PROJECT_DIR/agentcore/agentcore.json" ]; then
    mkdir -p "$PROJECT_PARENT"
    (cd "$PROJECT_PARENT" && agentcore create --name "$PROJECT_NAME" --template empty)
fi
cd "$PROJECT_DIR"

# Add the runtimes and the shared memory when they are not in agentcore.json yet
for name in "${ALL_AGENTS[@]}"; do
    if ! jq -e --arg n "$name" '.runtimes[]? | select(.name == $n)' agentcore/agentcore.json >/dev/null; then
        agentcore add runtime --name "$name" --language python --protocol HTTP
    fi
done
if ! jq -e --arg n "$MEMORY_NAME" '.memories[]? | select(.name == $n)' agentcore/agentcore.json >/dev/null; then
    agentcore add memory --name "$MEMORY_NAME" --event-expiry-duration 30 --strategies SEMANTIC,SUMMARIZATION
fi

# ─────────────────────────────────────────────────────────────────
# Stage the agent code: each runtime directory holds its agent as main.py,
# the shared config/ and tools/ packages, and a pyproject.toml built from
# requirements.txt.
# ─────────────────────────────────────────────────────────────────
echo "📦 Staging agent code..."
DEPENDENCIES=$(python3 - "$SQL_SERVER_DIR/requirements.txt" <<'PY'
import json, sys
lines = [l.strip() for l in open(sys.argv[1]) if l.strip() and not l.strip().startswith("#")]
print(",\n".join("    " + json.dumps(l) for l in lines))
PY
)
for name in "${ALL_AGENTS[@]}"; do
    dir="app/$name"
    mkdir -p "$dir"
    cp "$SQL_SERVER_DIR/agents/$name.py" "$dir/main.py"
    rm -rf "$dir/config" "$dir/tools"
    cp -r "$SQL_SERVER_DIR/config" "$dir/config"
    cp -r "$SQL_SERVER_DIR/tools" "$dir/tools"
    find "$dir" -name "__pycache__" -type d -prune -exec rm -rf {} +
    cat > "$dir/pyproject.toml" <<EOF
[project]
name = "${name//_/-}"
version = "0.1.0"
requires-python = ">=3.12,<3.13"
dependencies = [
$DEPENDENCIES
]
EOF
done

# ─────────────────────────────────────────────────────────────────
# Write role, VPC and environment variables into agentcore.json.
# Arguments: memory ID and the four sub-agent ARNs (empty on the first run).
# The execution role is the pre-provisioned AGENTCORE_ROLE_ARN, so the CLI
# does not create IAM roles.
# ─────────────────────────────────────────────────────────────────
apply_config() {
    local memory_id="$1" health_arn="$2" perf_arn="$3" sec_arn="$4" life_arn="$5"
    jq --arg role "$AGENTCORE_ROLE_ARN" \
       --arg subnet "$SUBNET1" --arg sg "$SECURITY_GROUP_ID" \
       --arg region "$AWS_REGION" --arg model "$BEDROCK_MODEL_ID" \
       --arg dbname "$DB_NAME" --arg dbinst "$DB_INSTANCE_ID" --arg dbsecret "$DB_SECRET_ID" \
       --arg sns "$SNS_TOPIC_NAME" --arg mid "$memory_id" \
       --arg health "$health_arn" --arg perf "$perf_arn" --arg sec "$sec_arn" --arg life "$life_arn" \
       'def opt($n; $v): if $v == "" then [] else [{ name: $n, value: $v }] end;
        .memories |= map(.executionRoleArn = $role)
        | .runtimes |= map(
            . + {
              networkMode: "VPC",
              networkConfig: { subnets: [$subnet], securityGroups: [$sg] },
              executionRoleArn: $role,
              envVars: (
                [
                  { name: "AWS_REGION",       value: $region },
                  { name: "BEDROCK_MODEL_ID", value: $model },
                  { name: "DB_NAME",          value: $dbname },
                  { name: "DB_INSTANCE_ID",   value: $dbinst },
                  { name: "DB_SECRET_ID",     value: $dbsecret },
                  { name: "SNS_TOPIC_NAME",   value: $sns }
                ]
                + opt("MEMORY_ID"; $mid)
                + (if .name == "supervisor_agent"
                   then opt("HEALTH_AGENT_ARN"; $health)
                      + opt("PERFORMANCE_AGENT_ARN"; $perf)
                      + opt("SECURITY_AGENT_ARN"; $sec)
                      + opt("LIFECYCLE_AGENT_ARN"; $life)
                   else [] end)
              )
            })' agentcore/agentcore.json > agentcore/agentcore.json.tmp
    mv agentcore/agentcore.json.tmp agentcore/agentcore.json
}

# Print the ARN of a deployed resource (resource type, name) from `agentcore status --json`
resource_arn() {
    jq -r --arg t "$1" --arg n "$2" \
        '[.resources[]? | select(.resourceType == $t and .name == $n) | .arn // empty] | first // ""' <<< "$STATUS"
}

read_status() {
    STATUS=$(agentcore status --json 2>/dev/null || echo '{"resources":[]}')
    jq -e . >/dev/null 2>&1 <<< "$STATUS" || STATUS='{"resources":[]}'
    MEMORY_ARN=$(resource_arn memory "$MEMORY_NAME")
    MEMORY_ID="${MEMORY_ARN##*/}"
    HEALTH_AGENT_ARN=$(resource_arn runtime database_health_agent)
    PERFORMANCE_AGENT_ARN=$(resource_arn runtime query_performance_agent)
    SECURITY_AGENT_ARN=$(resource_arn runtime security_audit_agent)
    LIFECYCLE_AGENT_ARN=$(resource_arn runtime data_lifecycle_agent)
    SUPERVISOR_AGENT_ARN=$(resource_arn runtime supervisor_agent)
}

# On a re-run the project is already deployed, so the IDs and ARNs are known up front
read_status
apply_config "$MEMORY_ID" "$HEALTH_AGENT_ARN" "$PERFORMANCE_AGENT_ARN" "$SECURITY_AGENT_ARN" "$LIFECYCLE_AGENT_ARN"
APPLIED="$MEMORY_ID|$HEALTH_AGENT_ARN|$PERFORMANCE_AGENT_ARN|$SECURITY_AGENT_ARN|$LIFECYCLE_AGENT_ARN"

echo "🔨 Building project..."
agentcore build

echo "🚀 Deploying memory and all 5 agents to private subnet $SUBNET1..."
agentcore deploy

# First deployment: the memory ID and sub-agent ARNs exist only now. Wire them in and redeploy.
read_status
CURRENT="$MEMORY_ID|$HEALTH_AGENT_ARN|$PERFORMANCE_AGENT_ARN|$SECURITY_AGENT_ARN|$LIFECYCLE_AGENT_ARN"
if [ "$CURRENT" != "$APPLIED" ]; then
    if [ -z "$MEMORY_ID" ] || [ -z "$HEALTH_AGENT_ARN" ] || [ -z "$PERFORMANCE_AGENT_ARN" ] \
        || [ -z "$SECURITY_AGENT_ARN" ] || [ -z "$LIFECYCLE_AGENT_ARN" ]; then
        echo "❌ Could not read the memory ID and sub-agent ARNs from 'agentcore status --json'."
        echo "   Run it from $PROJECT_DIR to check the deployed resources."
        exit 1
    fi
    echo "🔗 Wiring memory ID and sub-agent ARNs into the agents..."
    echo "  MEMORY_ID:             $MEMORY_ID"
    echo "  HEALTH_AGENT_ARN:      $HEALTH_AGENT_ARN"
    echo "  PERFORMANCE_AGENT_ARN: $PERFORMANCE_AGENT_ARN"
    echo "  SECURITY_AGENT_ARN:    $SECURITY_AGENT_ARN"
    echo "  LIFECYCLE_AGENT_ARN:   $LIFECYCLE_AGENT_ARN"
    apply_config "$MEMORY_ID" "$HEALTH_AGENT_ARN" "$PERFORMANCE_AGENT_ARN" "$SECURITY_AGENT_ARN" "$LIFECYCLE_AGENT_ARN"
    agentcore build
    agentcore deploy
    read_status
fi

# ─────────────────────────────────────────────────────────────────
# Update .env with fresh agent ARNs
# ─────────────────────────────────────────────────────────────────
echo "📝 Updating .env with new agent ARNs..."
ENV_FILE="$ROOT_DIR/.env"
touch "$ENV_FILE"
update_env() {
    local key="$1" value="$2" tmp
    [ -z "$value" ] && return 0
    tmp=$(mktemp)
    grep -v "^export ${key}=" "$ENV_FILE" > "$tmp" || true
    echo "export ${key}=${value}" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"
    rm -f "$tmp"
}
update_env HEALTH_AGENT_ARN "$HEALTH_AGENT_ARN"
update_env PERFORMANCE_AGENT_ARN "$PERFORMANCE_AGENT_ARN"
update_env SECURITY_AGENT_ARN "$SECURITY_AGENT_ARN"
update_env LIFECYCLE_AGENT_ARN "$LIFECYCLE_AGENT_ARN"
update_env SUPERVISOR_AGENT_ARN "$SUPERVISOR_AGENT_ARN"
echo "  ✅ .env updated"

echo ""
echo "🎉 All 5 agents deployed to private subnet: $SUBNET1"
echo ""
echo "Invoke an agent from the project directory:"
echo "  cd $PROJECT_DIR"
echo "  agentcore invoke --runtime supervisor_agent --payload '{\"prompt\": \"Give me a complete database health report\"}'"
