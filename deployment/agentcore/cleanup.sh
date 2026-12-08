#!/bin/bash
# cleanup.sh - Remove everything deploy.sh created with AgentCore CLI v1.
#
#   1. Preferred: `agentcore remove all --yes` + `agentcore deploy --yes` in the
#      project directory deploy.sh uses ($AGENTCORE_PROJECT_PARENT/dbopsAgents,
#      default $HOME/dbopsAgents). This tears the CloudFormation stack down.
#   2. Fallback / sweep: scripts/cleanup_agents.py deletes any runtime or memory
#      whose name starts with "dbopsAgents_" through the AWS API.
#
# Safe to re-run: missing project or resources are skipped.
set -eo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck disable=SC1091
[ -f "$ROOT_DIR/.env" ] && source "$ROOT_DIR/.env"
# shellcheck disable=SC1091
[ -f "$ROOT_DIR/.venv/bin/activate" ] && source "$ROOT_DIR/.venv/bin/activate"

AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
export AWS_REGION
export AWS_DEFAULT_REGION="$AWS_REGION"

PROJECT_NAME="dbopsAgents"
PROJECT_PARENT="${AGENTCORE_PROJECT_PARENT:-$HOME}"
PROJECT_DIR="$PROJECT_PARENT/$PROJECT_NAME"

echo "╔══════════════════════════════════════════════════════════════╗"
echo "║     🧹 Autonomous DBOps — Cleanup                            ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo "🌎 Region: $AWS_REGION"
echo "📁 Project directory: $PROJECT_DIR"
echo ""

if [ -f "$PROJECT_DIR/agentcore/agentcore.json" ] && command -v agentcore >/dev/null 2>&1; then
    echo "▶ Tearing down with the AgentCore CLI..."
    if (cd "$PROJECT_DIR" && agentcore remove all --yes && agentcore deploy --yes); then
        echo "✅ CLI teardown finished"
    else
        echo "⚠  CLI teardown failed; the API sweep below will remove what is left."
    fi
else
    echo "ℹ  No CLI project (or no agentcore command) found; using the API sweep only."
fi
echo ""

echo "▶ Sweeping leftover '${PROJECT_NAME}_*' runtimes and memories..."
python3 "$ROOT_DIR/scripts/cleanup_agents.py"
