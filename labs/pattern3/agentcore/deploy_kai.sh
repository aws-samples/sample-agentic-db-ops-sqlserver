#!/bin/bash
# Deploy Agent Kai to Amazon Bedrock AgentCore Runtime as "agent_kai", or refresh it.
#
# The workshop runs this once when your environment starts, so Kai is already deployed.
# Run it again after you change Kai's code (kai_layers.py, agent_kai.py or their tools):
#
#   bash /workshop/labs/pattern3/agentcore/deploy_kai.sh
#
# Kai is built from kai_layers.py (Pattern 3) with agentcore/main_layers.py. KAI_LAYER=4, the
# default, is the Kai the workshop deploys: the guardrails and the conversation, kept in AgentCore
# Memory (create_kai_memory.py). KAI_LAYER=0..3 deploys an earlier layer. KAI_LAYER_GRAPH=1 (the
# default) adds the travel graph. KAI_LAYER=none deploys agent_kai.py on its own with main.py.
#
# What it does:
#   1. Installs Kai's Python dependencies for the runtime (Python 3.12, arm64), once.
#      They are cached and reinstalled only when pyproject.toml changes.
#   2. Packages Kai's code with them as a .zip (direct code deployment, no container).
#   3. Uploads the .zip to the account's CDK staging bucket.
#   4. Creates the runtime "agent_kai", or updates it with the new code, then waits
#      until it is READY. The DEFAULT endpoint always serves the latest version.
set -euo pipefail

NAME="${KAI_RUNTIME_NAME:-agent_kai}"
AGENTCORE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Kai is pattern3 (agent_kai.py, kai_layers.py); its search tools are pattern4;
# common.py and lab_style.py are shared.
SRC="$(cd "$AGENTCORE_DIR/.." && pwd)"
P4="$(cd "$SRC/../pattern4" && pwd)"
SHARED="$(cd "$SRC/../shared" && pwd)"

# Settings come from the environment; /etc/environment has them when run at boot.
for v in AWS_REGION AGENTCORE_ROLE_ARN SUBNET1 SUBNET2 SECURITY_GROUP_ID DB_SECRET_ID NEPTUNE_ENDPOINT; do
  if [ -z "${!v:-}" ] && [ -f /etc/environment ]; then
    val=$(grep -E "^(export )?$v=" /etc/environment | tail -1 | sed -E "s/^(export )?$v=//; s/^['\"]//; s/['\"]$//")
    [ -n "$val" ] && export "$v=$val"
  fi
  [ -n "${!v:-}" ] || { echo "Missing $v"; exit 1; }
done
MODEL_ID="${KAI_MODEL_ID:-us.anthropic.claude-opus-5}"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="${KAI_CODE_BUCKET:-cdk-hnb659fds-assets-$ACCOUNT-$AWS_REGION}"
BUILD="${KAI_BUILD_DIR:-$HOME/.agent_kai_build}"
PY=$(command -v python3.11 || command -v python3)
KAI_LAYER="${KAI_LAYER:-4}"
[ "$KAI_LAYER" = "none" ] && KAI_LAYER=""
KAI_LAYER_GRAPH="${KAI_LAYER_GRAPH:-1}"
case "$KAI_LAYER" in ""|0|1|2|3|4) ;; *) echo "KAI_LAYER must be 0-4, or none for agent_kai.py on its own"; exit 1 ;; esac
mkdir -p "$BUILD"

# Fails closed: Kai connects as its least-privilege login, so deploy only when that login's
# secret exists. KAI_USE_ADMIN_LOGIN=1 deploys Kai on the admin login, as a deliberate choice.
KAI_USE_ADMIN_LOGIN="${KAI_USE_ADMIN_LOGIN:-0}"
if [ "$KAI_USE_ADMIN_LOGIN" != "1" ] && ! aws secretsmanager describe-secret --region "$AWS_REGION" \
     --secret-id dbops-infra-sqlserver-secret-kai >/dev/null 2>&1; then
  echo "Kai's login secret dbops-infra-sqlserver-secret-kai is missing, so Kai is not deployed."
  echo "Run: python3 /workshop/labs/pattern3/create_kai_login.py"
  exit 1
fi

echo "1. Dependencies"
DEPS_KEY=$(sha256sum "$AGENTCORE_DIR/pyproject.toml" | cut -c1-16)
if [ ! -f "$BUILD/deps/.built-$DEPS_KEY" ]; then
  rm -rf "$BUILD/deps"
  mapfile -t DEPS < <("$PY" -c 'import sys, tomllib; print("\n".join(tomllib.load(open(sys.argv[1], "rb"))["project"]["dependencies"]))' "$AGENTCORE_DIR/pyproject.toml")
  "$PY" -m pip install --quiet --disable-pip-version-check --target "$BUILD/deps" --platform manylinux2014_aarch64 \
    --implementation cp --python-version 3.12 --only-binary=:all: "${DEPS[@]}"
  touch "$BUILD/deps/.built-$DEPS_KEY"
else
  echo "   Cached."
fi

echo "2. Package"
STAGE="$BUILD/stage"; ZIP="$BUILD/agent_kai.zip"
rm -rf "$STAGE" "$ZIP"; mkdir -p "$STAGE"
cp -r "$BUILD/deps/." "$STAGE/"
cp "$SHARED"/common.py "$SHARED"/lab_style.py "$P4"/graph_search.py "$P4"/rank.py "$P4"/stay_rules.py "$SRC"/agent_kai.py "$STAGE/"
cp -r "$P4/ops" "$P4/queries" "$STAGE/"
if [ -n "$KAI_LAYER" ]; then
  cp "$SRC/kai_layers.py" "$STAGE/"
  cp "$AGENTCORE_DIR/main_layers.py" "$STAGE/main.py"
  echo "   Kai layer $KAI_LAYER (kai_layers.py)"
else
  cp "$AGENTCORE_DIR/main.py" "$STAGE/main.py"
fi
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
KEY="agent_kai/$(date -u +%Y%m%dT%H%M%SZ).zip"
# S3-managed encryption: the bucket's default KMS key is only for CDK's own roles.
aws s3 cp --only-show-errors --sse AES256 "$ZIP" "s3://$BUCKET/$KEY"

echo "4. Deploy"
ARTIFACT=$(printf '{"codeConfiguration":{"code":{"s3":{"bucket":"%s","prefix":"%s"}},"runtime":"PYTHON_3_12","entryPoint":["opentelemetry-instrument","main.py"]}}' "$BUCKET" "$KEY")
NETWORK=$(printf '{"networkMode":"VPC","networkModeConfig":{"subnets":["%s","%s"],"securityGroups":["%s"]}}' "$SUBNET1" "$SUBNET2" "$SECURITY_GROUP_ID")
# Kai's safety guardrail, created at setup. It applies only when USE_SAFETY_GUARDRAIL is True in agent_kai.py.
GUARDRAIL_ID=$(aws bedrock list-guardrails --region "$AWS_REGION" --query "guardrails[?name=='kai-safety-guardrail'].id | [0]" --output text 2>/dev/null || true)
[ "$GUARDRAIL_ID" = "None" ] && GUARDRAIL_ID=""
ENVVARS=$(printf '{"AWS_REGION":"%s","DB_SECRET_ID":"%s","NEPTUNE_ENDPOINT":"%s","BEDROCK_MODEL_ID":"%s","KAI_SAFETY_GUARDRAIL_ID":"%s","AGENT_OBSERVABILITY_ENABLED":"true","KAI_USE_ADMIN_LOGIN":"%s"}' "$AWS_REGION" "$DB_SECRET_ID" "$NEPTUNE_ENDPOINT" "$MODEL_ID" "$GUARDRAIL_ID" "$KAI_USE_ADMIN_LOGIN")
if [ -n "$KAI_LAYER" ]; then
  # Layer 4 keeps each conversation in AgentCore Memory, created at setup by create_kai_memory.py
  MEMORY_ID=$(aws bedrock-agentcore-control list-memories --region "$AWS_REGION" \
    --query "memories[?starts_with(id, 'kai_conversation_memory-') && status=='ACTIVE'].id | [0]" --output text 2>/dev/null || true)
  [ "$MEMORY_ID" = "None" ] && MEMORY_ID=""
  [ "$KAI_LAYER" = "4" ] && [ -z "$MEMORY_ID" ] && echo "   No kai_conversation_memory: run create_kai_memory.py. Kai keeps the conversation only while the runtime session lives."
  ENVVARS=$(printf '%s' "$ENVVARS" | "$PY" -c 'import json, sys; e = json.load(sys.stdin); e.update(KAI_LAYER=sys.argv[1], KAI_LAYER_GRAPH=sys.argv[2], KAI_MEMORY_ID=sys.argv[3]); print(json.dumps(e))' "$KAI_LAYER" "$KAI_LAYER_GRAPH" "$MEMORY_ID")
fi
ID=$(aws bedrock-agentcore-control list-agent-runtimes --region "$AWS_REGION" \
  --query "agentRuntimes[?agentRuntimeName=='$NAME'].agentRuntimeId | [0]" --output text)
if [ "$ID" = "None" ] || [ -z "$ID" ]; then
  ID=$(aws bedrock-agentcore-control create-agent-runtime --region "$AWS_REGION" --agent-runtime-name "$NAME" \
    --description "Agent Kai, the Atlas Adventures travel planner (Lab 3)" \
    --agent-runtime-artifact "$ARTIFACT" --role-arn "$AGENTCORE_ROLE_ARN" \
    --network-configuration "$NETWORK" --protocol-configuration serverProtocol=HTTP \
    --environment-variables "$ENVVARS" --query agentRuntimeId --output text)
  echo "   Created $NAME ($ID)"
else
  # Another deploy may still be running; update only once the runtime is READY again.
  for i in $(seq 1 60); do
    STATUS=$(aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query status --output text)
    case "$STATUS" in CREATING|UPDATING) echo "   $NAME is $STATUS; waiting..."; sleep 10 ;; *) break ;; esac
  done
  aws bedrock-agentcore-control update-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" \
    --agent-runtime-artifact "$ARTIFACT" --role-arn "$AGENTCORE_ROLE_ARN" \
    --network-configuration "$NETWORK" --protocol-configuration serverProtocol=HTTP \
    --environment-variables "$ENVVARS" --query agentRuntimeVersion --output text | sed 's/^/   Updated to version /'
fi

# AgentCore now starts the new version in your VPC, which takes about 4 minutes.
# ask_kai.py waits for READY on its own, so you can ask Kai right away.
echo "5. Wait for READY (about 4 minutes)"
# One line: the status when it changes, then a dot every 10 seconds.
LAST=""; START=$SECONDS
for i in $(seq 1 60); do
  STATUS=$(aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query status --output text)
  E=$((SECONDS - START))
  case "$STATUS" in
    READY) [ -n "$LAST" ] && echo; echo "   $NAME is READY after $((E / 60))m $((E % 60))s"; exit 0 ;;
    *FAILED*) echo; echo "   $NAME status: $STATUS"; aws bedrock-agentcore-control get-agent-runtime --region "$AWS_REGION" --agent-runtime-id "$ID" --query failureReason --output text; exit 1 ;;
  esac
  if [ "$STATUS" != "$LAST" ]; then printf '   %s ' "$STATUS"; LAST=$STATUS; else printf '.'; fi
  sleep 10
done
echo; echo "   Timed out waiting for READY (last status: $STATUS)"; exit 1
