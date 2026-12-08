# AgentCore Deployment

Deploy all 5 SQL Server agents to [Amazon Bedrock AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html) with shared memory and VPC networking. For an overview of the agents, tools, and memory, see the [main README](../../README.md#custom-multi-agent-system-on-amazon-bedrock-agentcore).

Run every command in this guide from the repo root.

**Contents:** [Quick Start](#quick-start) · [Infrastructure setup](#2-infrastructure-setup) · [Deploy](#5-deploy-all-agents) · [Cleanup](#7-cleanup) · [Repository Structure](#repository-structure) · [IAM](#iam)

## Quick Start

### Prerequisites

- AWS account with Amazon Bedrock model access (Claude Opus 5)
- Amazon RDS for SQL Server instance (see [Infrastructure Setup](#2-infrastructure-setup) below)
- Python 3.10+
- Node.js 20.12 or later, [uv](https://docs.astral.sh/uv/), and `jq`
- [AgentCore CLI](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-cli-way-to-interact.html) v1 (`@aws/agentcore`) installed:
  ```bash
  npm install -g @aws/agentcore
  agentcore --version
  ```
  If `agentcore --version` reports an error, an older Python `agentcore` command is shadowing the npm one. Remove the old package (`pip uninstall bedrock-agentcore-starter-toolkit`) and open a new terminal.
- AWS credentials that can call AgentCore APIs and assume the AWS CDK bootstrap roles. AgentCore CLI v1 deploys with AWS CDK, and the first `agentcore deploy` bootstraps CDK in your account and Region. See [Get started with the AgentCore CLI](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-get-started-cli.html) for the prerequisites.

### 1. Clone and set up

```bash
git clone https://github.com/aws-samples/sample-agentic-db-ops-sqlserver.git
cd sample-agentic-db-ops-sqlserver

# Create Python virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install -r db-engines/sql-server/requirements.txt
```

### 2. Infrastructure setup

> **Set your AWS region first.** Pick one region and use it for everything (CloudFormation,
> `.env`, and the AgentCore CLI). The deploy scripts read `AWS_REGION` from `.env`, and the
> infrastructure template's `SetEnvVarsCommand` output sets it for you. Export it now so the
> CloudFormation commands below target the right region:
>
> ```bash
> export AWS_REGION=us-east-1            # change to your region, e.g. us-west-2
> export AWS_DEFAULT_REGION=$AWS_REGION  # the agentcore/AWS CLI honor this
> ```
>
> **Important — AgentCore supported AZs:** Bedrock AgentCore Runtime only supports specific Availability Zones. See [AgentCore VPC supported Availability Zones](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-vpc.html#agentcore-supported-azs).

You have two options depending on whether you already have an RDS SQL Server instance.

#### Option A: Deploy everything with CloudFormation (recommended for new setups)

This creates a VPC, private subnets, VPC endpoints, RDS SQL Server, SNS topic, and a Windows bastion host.

```bash
aws cloudformation deploy \
  --template-file templates/infrastructure.yaml \
  --stack-name dbops-infra \
  --region "$AWS_REGION" \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides AlertEmail=your-email@example.com
```

After the stack completes, proceed to Step 3 to create the IAM role, then generate your `.env` file in Step 4.

#### Option B: Use your existing RDS SQL Server

Your existing setup needs:
- An RDS SQL Server instance with Database Insights enabled and CloudWatch Logs exports (`error`, `agent`)
- A Secrets Manager secret with database `username` and `password`
- At least one private subnet with a security group allowing outbound 443 and inbound 1433 to RDS
- VPC endpoints (or a NAT gateway) for AWS service access
- An SNS topic for alerts (optional)

First create your `.env` file with the required variables:

```bash
cat > .env << 'EOF'
export DB_INSTANCE_ID=your-rds-instance-id
export DB_SECRET_ID=arn:aws:secretsmanager:us-east-1:123456789012:secret:your-secret-name
export AWS_REGION=us-east-1
export AWS_DEFAULT_REGION=us-east-1
export SNS_TOPIC_NAME=your-sns-topic-name
export SECURITY_GROUP_ID=sg-xxxxxxxxx
export SUBNET1=subnet-xxxxxxxxx
export AGENTCORE_ROLE_ARN=arn:aws:iam::123456789012:role/AgentCoreDBOpsRole
EOF
```

Then run the prerequisites validator:

```bash
source .env && source .venv/bin/activate
python3 scripts/validate_prerequisites.py
```

This checks your networking, security groups, RDS configuration, and secrets. Fix any failures before proceeding.

If your private subnets don't have a NAT gateway, deploy VPC endpoints:

  ```bash
  aws cloudformation deploy \
    --template-file templates/vpc-endpoints.yaml \
    --stack-name dbops-vpc-endpoints \
    --region "$AWS_REGION" \
    --parameter-overrides \
      VpcId=vpc-xxxxxxxxx \
      PrivateSubnetIds=subnet-xxxxxxxxx,subnet-yyyyyyyyy \
      VpcCidr=10.0.0.0/16 \
      PrivateRouteTableId=rtb-xxxxxxxxx
  ```

  > **Note:** If your private subnets already have a NAT gateway, you can skip VPC endpoints — agents will reach AWS services through the NAT. However, VPC endpoints are recommended to keep traffic on the AWS network and avoid NAT data processing costs.

### 3. Create the IAM execution role

```bash
aws cloudformation deploy \
  --template-file templates/agentcore-role.yaml \
  --stack-name dbops-agentcore-role \
  --region "$AWS_REGION" \
  --capabilities CAPABILITY_NAMED_IAM
```

### 4. Configure environment variables

If you used **Option A**, generate your `.env` file from both CloudFormation stacks:

```bash
eval "$(aws cloudformation describe-stacks --stack-name dbops-infra --region "$AWS_REGION" \
  --query 'Stacks[0].Outputs[?OutputKey==`SetEnvVarsCommand`].OutputValue' \
  --output text)"

ROLE_ARN=$(aws cloudformation describe-stacks --stack-name dbops-agentcore-role --region "$AWS_REGION" \
  --query 'Stacks[0].Outputs[?OutputKey==`RoleArn`].OutputValue' --output text)

cat > .env << EOF
export DB_INSTANCE_ID=$DB_INSTANCE_ID
export DB_SECRET_ID=$DB_SECRET_ID
export AWS_REGION=$AWS_REGION
export AWS_DEFAULT_REGION=$AWS_REGION
export SNS_TOPIC_NAME=$SNS_TOPIC_NAME
export SECURITY_GROUP_ID=$SECURITY_GROUP_ID
export SUBNET1=$SUBNET1
export SUBNET2=$SUBNET2
export AGENTCORE_ROLE_ARN=$ROLE_ARN
EOF
```

If you used **Option B**, add the role ARN to your existing `.env`:

```bash
ROLE_ARN=$(aws cloudformation describe-stacks --stack-name dbops-agentcore-role --region "$AWS_REGION" \
  --query 'Stacks[0].Outputs[?OutputKey==`RoleArn`].OutputValue' --output text)

echo "export AGENTCORE_ROLE_ARN=$ROLE_ARN" >> .env
```

### 5. Deploy all agents

```bash
./deployment/agentcore/deploy.sh
```

This script uses the AgentCore CLI v1 project workflow:
1. Creates an AgentCore project named `dbopsAgents` in `$HOME` (set `AGENTCORE_PROJECT_PARENT` to use another directory) with `agentcore create --template empty`
2. Adds the 5 agents as runtimes with `agentcore add runtime`, and the shared memory (semantic + summarization strategies) with `agentcore add memory`
3. Copies each agent's code, `config/`, and `tools/` into its runtime directory
4. Writes the `AGENTCORE_ROLE_ARN` execution role, VPC settings (`SUBNET1`, `SECURITY_GROUP_ID`), and environment variables into `agentcore/agentcore.json`, so the CLI does not create IAM roles
5. Runs `agentcore build` and `agentcore deploy`
6. Reads the memory ID and runtime ARNs from `agentcore status --json`, passes them to the agents (the Supervisor receives the four sub-agent ARNs), and redeploys
7. Updates `.env` with the new agent ARNs

The script is safe to re-run. It reuses the existing project and deploys only the changes.

### 6. Start using

Run `agentcore` commands from the project directory (`cd ~/dbopsAgents`, or the directory you set with `AGENTCORE_PROJECT_PARENT`). Start with the Supervisor agent — it routes your request to the right sub-agent(s) automatically:

```bash
cd ~/dbopsAgents

# Full investigation (Supervisor routes to sub-agents and correlates findings)
agentcore invoke --runtime supervisor_agent --payload '{"prompt": "Give me a complete database health report"}'

# Ask anything — Supervisor decides which agents to call
agentcore invoke --runtime supervisor_agent --payload '{"prompt": "Why is the database slow?"}'
agentcore invoke --runtime supervisor_agent --payload '{"prompt": "Run a security audit"}'
```

You can also call individual agents directly if you know which domain you need:

```bash
agentcore invoke --runtime database_health_agent --payload '{"prompt": "What is the current CPU utilization?"}'
agentcore invoke --runtime query_performance_agent --payload '{"prompt": "Show me the top 5 slowest queries"}'
agentcore invoke --runtime security_audit_agent --payload '{"prompt": "Check TDE encryption status"}'
agentcore invoke --runtime data_lifecycle_agent --payload '{"prompt": "What are the current table sizes?"}'
```

Check the deployed resources and their ARNs with `agentcore status --json`.

### 7. Cleanup

```bash
# Remove all agents and shared memory (AgentCore CLI v1 project)
cd ~/dbopsAgents
agentcore remove all --yes
agentcore deploy --yes   # deploying a project with no resources removes the deployed stack

# Only for agents deployed by an earlier, toolkit-based version of deploy.sh
# (run from the repo root after `source .env && source .venv/bin/activate`):
# python3 scripts/cleanup_agents.py

# Remove VPC endpoints (if you deployed with Option B)
aws cloudformation delete-stack --stack-name dbops-vpc-endpoints --region "$AWS_REGION"

# Remove IAM role
aws cloudformation delete-stack --stack-name dbops-agentcore-role --region "$AWS_REGION"

# Remove infrastructure (if you deployed with Option A)
aws cloudformation delete-stack --stack-name dbops-infra --region "$AWS_REGION"
```

> **Note:** AgentCore VPC ENIs are shared resources that may persist for up to 8 hours after agent deletion. If the infrastructure stack delete fails due to ENI dependencies on the subnet or security group, wait for the ENIs to be auto-released and retry.

## Repository Structure

| Path | Description |
|------|-------------|
| 📜 `deployment/agentcore/deploy.sh` | Creates the AgentCore CLI v1 project, then builds and deploys shared memory + all 5 agents |
| 📜 `.env` | Your environment variables for the multi-agent system (see [step 4](#4-configure-environment-variables)) |
| **db-engines/sql-server/** | |
| ├── 🤖 `agents/` | Agent definitions (5 agents) |
| ├── 🔧 `tools/` | `@tool` functions grouped by domain + `shared_utils.py` |
| ├── ⚙️ `config/settings.py` | All configuration in one place |
| └── 📦 `requirements.txt` | Python dependencies |
| **scripts/** | |
| ├── ✅ `validate_prerequisites.py` | Checks infra requirements (Option B) |
| ├── 🧠 `setup_memory.py` | Creates shared memory with boto3 (no longer used by `deploy.sh`, which adds the memory with `agentcore add memory`) |
| └── 🧹 `cleanup_agents.py` | Deletes agents + shared memory deployed by earlier, toolkit-based versions of `deploy.sh` |
| **templates/** | CloudFormation templates |
| ├── 🏗️ `infrastructure.yaml` | VPC, RDS, VPC endpoints, SNS, bastion |
| ├── 🔐 `agentcore-role.yaml` | IAM execution role for agents |
| └── 🌐 `vpc-endpoints.yaml` | Standalone VPC endpoints (existing VPCs) |
| **documentation/** | Guides and architecture docs |
| **labs/** | Notebooks, SQL load generators, and demo apps |

## Networking

All agents run in private subnets with no direct internet access. AWS service communication happens exclusively through VPC endpoints. This keeps all traffic on the AWS network and eliminates the need for a NAT gateway.

See [config/settings.py](../../db-engines/sql-server/config/settings.py) for the full VPC endpoint list with descriptions of which agent uses each endpoint.

## IAM

The AgentCore execution role (`templates/agentcore-role.yaml`) follows least-privilege principles:

- Bedrock model invocation (Claude Opus 5)
- A2A agent invocation (Supervisor → sub-agents)
- Database Insights read access
- CloudWatch metrics and logs read access
- RDS describe operations (read-only)
- Secrets Manager read access (DB credentials)
- SNS publish (alert notifications)
- CloudTrail lookup (security audit)
- AgentCore Memory read/write

See [templates/README.md](../../templates/README.md) for setup instructions.

## Configuration

All configuration lives in [`config/settings.py`](../../db-engines/sql-server/config/settings.py). Values are read from environment variables set in `.env`. See [config/README.md](../../db-engines/sql-server/config/README.md) for the full list.

## Resources

- [Amazon Bedrock AgentCore Documentation](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html)
- [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html)
- [Strands Agents SDK](https://github.com/strands-agents/sdk-python)
- [AgentCore Memory Session Manager](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/strands-sdk-memory.html)

## Files

| File | Description |
|------|-------------|
| `deploy.sh` | Creates the AgentCore CLI v1 project, then builds and deploys shared memory + all 5 agents |
| `cleanup.sh` | Thin wrapper around `scripts/cleanup_agents.py`, for agents deployed by earlier, toolkit-based versions of `deploy.sh` |
