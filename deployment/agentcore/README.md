# AgentCore Deployment

Deploy all 5 SQL Server agents to [Amazon Bedrock AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html) with shared memory and VPC networking. For an overview of the agents, tools, and memory, see the [main README](../../README.md#custom-multi-agent-system-on-amazon-bedrock-agentcore).

Run every command in this guide from the repo root.

**Contents:** [Quick Start](#quick-start) · [Infrastructure setup](#2-infrastructure-setup) · [Deploy](#5-deploy-all-agents) · [Cleanup](#7-cleanup) · [Repository Structure](#repository-structure) · [IAM](#iam)

## Quick Start

### Prerequisites

- AWS account with Amazon Bedrock model access (Claude Sonnet)
- Amazon RDS for SQL Server instance (see [Infrastructure Setup](#2-infrastructure-setup) below)
- Python 3.10+
- [AgentCore Starter Toolkit](https://aws.github.io/bedrock-agentcore-starter-toolkit/) installed:
  ```bash
  pip install bedrock-agentcore-starter-toolkit
  ```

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

This script:
1. Creates shared memory with semantic + summarization strategies
2. Deploys all 5 agents to AgentCore Runtime in your private subnet
3. Resolves sub-agent ARNs and passes them to the Supervisor
4. Automatically updates `.env` with the new agent ARNs
5. Generates `.bedrock_agentcore.yaml` for `agentcore invoke` CLI usage

### 6. Start using

Start with the Supervisor agent — it routes your request to the right sub-agent(s) automatically:

```bash
# Full investigation (Supervisor routes to sub-agents and correlates findings)
agentcore invoke --agent supervisor_agent '{"prompt": "Give me a complete database health report"}'

# Ask anything — Supervisor decides which agents to call
agentcore invoke --agent supervisor_agent '{"prompt": "Why is the database slow?"}'
agentcore invoke --agent supervisor_agent '{"prompt": "Run a security audit"}'
```

You can also call individual agents directly if you know which domain you need:

```bash
agentcore invoke --agent database_health_agent '{"prompt": "What is the current CPU utilization?"}'
agentcore invoke --agent query_performance_agent '{"prompt": "Show me the top 5 slowest queries"}'
agentcore invoke --agent security_audit_agent '{"prompt": "Check TDE encryption status"}'
agentcore invoke --agent data_lifecycle_agent '{"prompt": "What are the current table sizes?"}'
```

### 7. Cleanup

```bash
# Remove all agents and shared memory
source .env && source .venv/bin/activate
python3 scripts/cleanup_agents.py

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
| 📜 `deployment/agentcore/deploy.sh` | Deploys shared memory + all 5 agents |
| 📜 `.env` | Your environment variables for the multi-agent system (see [step 4](#4-configure-environment-variables)) |
| **db-engines/sql-server/** | |
| ├── 🤖 `agents/` | Agent definitions (5 agents) |
| ├── 🔧 `tools/` | `@tool` functions grouped by domain + `shared_utils.py` |
| ├── ⚙️ `config/settings.py` | All configuration in one place |
| └── 📦 `requirements.txt` | Python dependencies |
| **scripts/** | |
| ├── ✅ `validate_prerequisites.py` | Checks infra requirements (Option B) |
| ├── 🧠 `setup_memory.py` | Creates shared memory |
| └── 🧹 `cleanup_agents.py` | Deletes agents + shared memory |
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

- Bedrock model invocation (Claude Sonnet)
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
| `deploy.sh` | Deploys shared memory + all 5 agents |
| `cleanup.sh` | Thin wrapper (actual cleanup is `scripts/cleanup_agents.py`) |
