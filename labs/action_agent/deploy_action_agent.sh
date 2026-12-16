#!/bin/bash
# Deploy the Action Agent to Amazon Bedrock AgentCore Runtime as "dbops_action_agent" (A2A),
# or push your change to it, and keep it registered as a remote agent in the sql-server-dbops
# Agent Space.
#
# The workshop runs this once when your environment starts. Run it again after you change the
# agent (agent.py), for example after you add execute_sql in Lab 1:
#
#   bash /workshop/labs/action_agent/deploy_action_agent.sh
#
# What it does:
#   1. Installs the agent's Python dependencies for the runtime (Python 3.12, arm64), once.
#   2. Packages the agent's code with them as a .zip (direct code deployment, no container).
#   3. Uploads the .zip to the account's CDK staging bucket.
#   4. Creates the runtime, or updates it with your code, then waits until it is READY. When
#      ~/.dbops_env has your guardrail and approval workflow (Lab 1), the runtime gets them too.
#   5. Registers the runtime as a remote agent and associates it with the Agent Space, once.
set -euo pipefail

NAME="${ACTION_AGENT_RUNTIME_NAME:-dbops_action_agent}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LABS="$(cd "$HERE/.." && pwd)"

# Settings come from the environment; /etc/environment has them when run at boot.
for v in AWS_REGION AGENTCORE_ROLE_ARN SUBNET1 SUBNET2 SECURITY_GROUP_ID DB_SECRET_ID DB_INSTANCE_ID; do
  if [ -z "${!v:-}" ] && [ -f /etc/environment ]; then
    val=$(grep -E "^(export )?$v=" /etc/environment | tail -1 | sed -E "s/^(export )?$v=//; s/^['\"]//; s/['\"]$//")
    [ -n "$val" ] && export "$v=$val"
  fi
  [ -n "${!v:-}" ] || { echo "Missing $v"; exit 1; }
done
# Lab 1 writes the guardrail and approval workflow settings here
[ -f "$HOME/.dbops_env" ] && source "$HOME/.dbops_env"

MODEL_ID="${ACTION_AGENT_MODEL_ID:-us.anthropic.claude-opus-5}"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="${ACTION_AGENT_CODE_BUCKET:-cdk-hnb659fds-assets-$ACCOUNT-$AWS_REGION}"
BUILD="${ACTION_AGENT_BUILD_DIR:-$HOME/.action_agent_build}"
PY=$(command -v python3.11 || command -v python3)
mkdir -p "$BUILD"

echo "1. Dependencies"
DEPS_KEY=$(sha256sum "$HERE/pyproject.toml" | cut -c1-16)
if [ ! -f "$BUILD/deps/.built-$DEPS_KEY" ]; then
  rm -rf "$BUILD/deps"
  mapfile -t DEPS < <("$PY" -c 'import sys, tomllib; print("\n".join(tomllib.load(open(sys.argv[1], "rb"))["project"]["dependencies"]))' "$HERE/pyproject.toml")
  "$PY" -m pip install --quiet --disable-pip-version-check --target "$BUILD/deps" --platform manylinux2014_aarch64 \
    --implementation cp --python-version 3.12 --only-binary=:all: "${DEPS[@]}"
  touch "$BUILD/deps/.built-$DEPS_KEY"
else
  echo "   Cached."
fi

echo "2. Package"
STAGE="$BUILD/stage"; ZIP="$BUILD/action_agent.zip"
rm -rf "$STAGE" "$ZIP"; mkdir -p "$STAGE"
cp -r "$BUILD/deps/." "$STAGE/"
cp "$HERE/agent.py" "$HERE/main.py" "$LABS/interactive_agents/actions_agent_interactive.py" \
   "$LABS/interactive_agents/action_hooks.py" "$STAGE/"
find "$STAGE" -name "__pycache__" -prune -exec rm -rf {} +
"$PY" - "$STAGE" "$ZIP" <<'PY'
import os, sys, zipfile
stage, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for root, _, files in os.walk(stage):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, stage))
PY
echo "   $(du -h "$ZIP" | cut -f1)"

echo "3. Upload"
KEY="action_agent/$(date -u +%Y%m%dT%H%M%SZ).zip"
# S3-managed encryption: the bucket's default KMS key is only for CDK's own roles.
aws s3 cp --no-progress --sse AES256 "$ZIP" "s3://$BUCKET/$KEY"

echo "4. Deploy"
ARTIFACT=$(printf '{"codeConfiguration":{"code":{"s3":{"bucket":"%s","prefix":"%s"}},"runtime":"PYTHON_3_12","entryPoint":["opentelemetry-instrument","main.py"]}}' "$BUCKET" "$KEY")
NETWORK=$(printf '{"networkMode":"VPC","networkModeConfig":{"subnets":["%s","%s"],"securityGroups":["%s"]}}' "$SUBNET1" "$SUBNET2" "$SECURITY_GROUP_ID")
# The agent runs as the least-privilege login dbops_action_agent when create_agent_login.py has made it
AGENT_DB_SECRET=$(aws secretsmanager describe-secret --region "$AWS_REGION" --secret-id dbops-infra-sqlserver-secret-action-agent --query Name --output text 2>/dev/null || true)
[ -n "$AGENT_DB_SECRET" ] && [ "$AGENT_DB_SECRET" != "None" ] && export AGENT_DB_SECRET_ID="$AGENT_DB_SECRET"
ENVVARS=$("$PY" - <<'PY'
import json, os
keys = ["AWS_REGION", "DB_SECRET_ID", "DB_INSTANCE_ID", "BEDROCK_GUARDRAIL_ID", "BEDROCK_GUARDRAIL_VERSION",
        "APPROVAL_API_URL", "APPROVAL_TABLE_NAME", "APPROVAL_SNS_TOPIC_ARN"]
env = {k: os.environ[k] for k in keys if os.environ.get(k)}
if os.environ.get("AGENT_DB_SECRET_ID"):
    env["DB_SECRET_ID"] = os.environ["AGENT_DB_SECRET_ID"]
env.update({"DB_NAME": "TravelHub", "BEDROCK_MODEL_ID": os.environ.get("ACTION_AGENT_MODEL_ID", "us.anthropic.claude-opus-5"),
            "AGENT_OBSERVABILITY_ENABLED": "true"})
print(json.dumps(env))
PY
)
ID=$(aws bedrock-agentcore-control list-agent-runtimes --region "$AWS_REGION" \
  --query "agentRuntimes[?agentRuntimeName=='$NAME'].agentRuntimeId | [0]" --output text)
if [ "$ID" = "None" ] || [ -z "$ID" ]; then
  ID=$(aws bedrock-agentcore-control create-agent-runtime --region "$AWS_REGION" --agent-runtime-name "$NAME" \
    --description "Action Agent: applies approved SQL Server fixes for AWS Ops Agent (A2A)" \
    --agent-runtime-artifact "$ARTIFACT" --role-arn "$AGENTCORE_ROLE_ARN" \
    --network-configuration "$NETWORK" --protocol-configuration serverProtocol=A2A \
    --environment-variables "$ENVVARS" --query agentRuntimeId --output text)
  aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" \
    --query "{runtime: agentRuntimeName, id: agentRuntimeId, version: agentRuntimeVersion, status: status, protocol: protocolConfiguration.serverProtocol}" --output table
else
  # Another deploy may still be running; update only once the runtime is READY again.
  for i in $(seq 1 60); do
    STATUS=$(aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query status --output text)
    case "$STATUS" in CREATING|UPDATING) echo "   $NAME is $STATUS; waiting..."; sleep 10 ;; *) break ;; esac
  done
  aws bedrock-agentcore-control update-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" \
    --agent-runtime-artifact "$ARTIFACT" --role-arn "$AGENTCORE_ROLE_ARN" \
    --network-configuration "$NETWORK" --protocol-configuration serverProtocol=A2A \
    --environment-variables "$ENVVARS" \
    --query "{runtime: agentRuntimeArn, version: agentRuntimeVersion, status: status}" --output table
fi

echo "5. Wait for READY (about 4 minutes)"
# One line: the status when it changes, then a dot every 10 seconds.
READY=""; LAST=""; START=$SECONDS
for i in $(seq 1 60); do
  STATUS=$(aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query status --output text)
  case "$STATUS" in
    READY) READY=1; break ;;
    *FAILED*) echo; echo "   $NAME status: $STATUS"; aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query failureReason --output text; exit 1 ;;
  esac
  if [ "$STATUS" != "$LAST" ]; then printf '   %s ' "$STATUS"; LAST=$STATUS; else printf '.'; fi
  sleep 10
done
E=$((SECONDS - START))
[ -n "$READY" ] || { echo; echo "   Timed out waiting for READY (last status: $STATUS)"; exit 1; }
[ -n "$LAST" ] && echo
echo "   READY after $((E / 60))m $((E % 60))s"
aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" \
  --query "{runtime: agentRuntimeName, version: agentRuntimeVersion, status: status, protocol: protocolConfiguration.serverProtocol, updated: lastUpdatedAt, guardrail: environmentVariables.BEDROCK_GUARDRAIL_ID, approvals: environmentVariables.APPROVAL_TABLE_NAME}" --output table

echo "6. Remote agent in the Agent Space"
ARN=$(aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query agentRuntimeArn --output text)
CARD="https://bedrock-agentcore.$AWS_REGION.amazonaws.com/runtimes/$("$PY" -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$ARN")/invocations/.well-known/agent-card.json"
SPACE_ID=$(aws devops-agent list-agent-spaces --region "$AWS_REGION" --query "agentSpaces[?name=='sql-server-dbops'].agentSpaceId | [0]" --output text)
INVOKE_ROLE=$(aws iam get-role --role-name dbops-action-agent-invoke --query Role.Arn --output text)
SERVICE_ID=$(aws devops-agent list-services --region "$AWS_REGION" --filter-service-type remoteagentsigv4 \
  --query "services[?name=='$NAME' || additionalServiceDetails.remoteagentsigv4.name=='$NAME'].serviceId | [0]" --output text)
if [ "$SERVICE_ID" = "None" ] || [ -z "$SERVICE_ID" ]; then
  DETAILS=$("$PY" -c 'import json, sys; n, e, r, role = sys.argv[1:]; print(json.dumps({"remoteagentsigv4": {"name": n, "endpoint": e,
    "description": "Action Agent: applies approved SQL Server fixes (A2A on AgentCore Runtime)",
    "authorizationConfig": {"region": r, "service": "bedrock-agentcore", "roleArn": role}}}))' "$NAME" "$CARD" "$AWS_REGION" "$INVOKE_ROLE")
  SERVICE_ID=$(aws devops-agent register-service --region "$AWS_REGION" --service remoteagentsigv4 --name "$NAME" \
    --service-details "$DETAILS" --query serviceId --output text)
  echo "   Registered $NAME as remote agent $SERVICE_ID"
else
  echo "   $NAME already registered ($SERVICE_ID)"
fi
aws devops-agent list-services --region "$AWS_REGION" --filter-service-type remoteagentsigv4 \
  --query "services[?serviceId=='$SERVICE_ID'].{remoteAgent: name, serviceId: serviceId, endpoint: additionalServiceDetails.remoteagentsigv4.endpoint}" --output table
ASSOC=$(aws devops-agent list-associations --region "$AWS_REGION" --agent-space-id "$SPACE_ID" --filter-service-types remoteagentsigv4 \
  --query "associations[?serviceId=='$SERVICE_ID'].associationId | [0]" --output text)
if [ "$ASSOC" = "None" ] || [ -z "$ASSOC" ]; then
  aws devops-agent associate-service --region "$AWS_REGION" --agent-space-id "$SPACE_ID" --service-id "$SERVICE_ID" \
    --configuration '{"remoteagentsigv4": {}}' >/dev/null
  echo "   Associated with sql-server-dbops"
else
  echo "   Already associated with sql-server-dbops"
fi
aws devops-agent list-associations --region "$AWS_REGION" --agent-space-id "$SPACE_ID" \
  --query "associations[].{serviceId: serviceId, status: status}" --output table
