# Templates

CloudFormation templates and IAM policy documents for infrastructure setup.

## Two IAM Roles Required

| Role | Who Uses It | Purpose |
|------|-------------|---------|
| **AgentCore Execution Role** | AgentCore Runtime (cloud) | Assumed by agents to call AWS services (Bedrock, RDS, CloudWatch, etc.) |
| **Operator Role** | You / your server / CI/CD | Assumed by the person running `agentcore deploy`, `agentcore invoke`, and `./deployment/agentcore/deploy.sh` |

---

## 1. AgentCore Execution Role

The role that AgentCore Runtime assumes to run your agents.

### Option A: CloudFormation (recommended)

```bash
aws cloudformation deploy \
  --template-file templates/agentcore-role.yaml \
  --stack-name dbops-agentcore-role \
  --capabilities CAPABILITY_NAMED_IAM

export AGENTCORE_ROLE_ARN=$(aws cloudformation describe-stacks \
  --stack-name dbops-agentcore-role \
  --query 'Stacks[0].Outputs[?OutputKey==`RoleArn`].OutputValue' \
  --output text)
```

### Option B: AWS CLI

```bash
aws iam create-role \
  --role-name AgentCoreDBOpsRole \
  --assume-role-policy-document file://templates/agentcore-trust-policy.json

aws iam put-role-policy \
  --role-name AgentCoreDBOpsRole \
  --policy-name AgentCoreDBOpsPolicy \
  --policy-document file://templates/agentcore-policy.json

aws iam attach-role-policy \
  --role-name AgentCoreDBOpsRole \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSAppRunnerServicePolicyForECRAccess

export AGENTCORE_ROLE_ARN=$(aws iam get-role --role-name AgentCoreDBOpsRole --query 'Role.Arn' --output text)
```

---

## 2. Operator Role

The permissions needed on the machine where you run `deployment/agentcore/deploy.sh` and `agentcore invoke`. Attach `operator-policy.json` to your IAM user, role, or instance profile.

```bash
# For an IAM user
aws iam put-user-policy \
  --user-name your-username \
  --policy-name DBOpsOperatorPolicy \
  --policy-document file://templates/operator-policy.json

# For an EC2 instance role
aws iam put-role-policy \
  --role-name your-instance-role \
  --policy-name DBOpsOperatorPolicy \
  --policy-document file://templates/operator-policy.json
```

---

## Files

| File | Description |
|------|-------------|
| `agentcore-role.yaml` | CloudFormation — creates the AgentCore execution role + inline policy |
| `agentcore-trust-policy.json` | Trust policy — allows `bedrock-agentcore.amazonaws.com` to assume the role |
| `agentcore-policy.json` | AgentCore execution policy — what agents can do (Bedrock, RDS, CloudWatch, etc.) |
| `operator-policy.json` | Operator policy — what you need to deploy and invoke agents |

## AgentCore Execution Role — Permissions

| Sid | Actions | Used By |
|-----|---------|---------|
| BedrockModelInvocation | `bedrock:InvokeModel`, `InvokeModelWithResponseStream` | All agents |
| AgentCoreA2AInvocation | `bedrock-agentcore:InvokeAgentRuntime` | Supervisor |
| DatabaseInsights | `pi:GetResourceMetrics`, `DescribeDimensionKeys`, `GetDimensionKeyDetails` | Database Health |
| KMSDecryptForDatabaseInsights | `kms:Decrypt`, `DescribeKey` (scoped via `kms:ViaService` condition) | Database Health |
| KMSForSecretsAndSNS | `kms:Decrypt`, `GenerateDataKey*`, `DescribeKey` (scoped via `kms:ViaService` to Secrets Manager and SNS) | All agents |
| CloudWatchMetrics | `cloudwatch:GetMetricStatistics`, `GetMetricData`, `ListMetrics`, `DescribeAlarms` | Health, Lifecycle |
| RDSReadOnly | `rds:Describe*` (6 specific actions) | Health, Security, Lifecycle |
| SecretsManagerDBCredentials | `secretsmanager:GetSecretValue` | Query Perf, Security, Lifecycle |
| SNSPublishAlerts | `sns:Publish`, `ListTopics` | All agents |
| CloudWatchLogsQuery | `logs:StartQuery`, `GetQueryResults`, `StopQuery` (scoped to `/aws/rds/*`) | Security |
| CloudWatchLogsAgentLogging | `logs:CreateLogGroup`, `CreateLogStream`, `PutLogEvents` (scoped to `/aws/bedrock-agentcore/*`) | All agents |
| CloudTrailLookup | `cloudtrail:LookupEvents` | Security |
| AgentCoreMemory | 12 memory actions (scoped to `memory/*`) | All agents |
| ECRContainerPull | ECR auth + image pull | All agents |
| OpenTelemetryTracing | `xray:PutTraceSegments`, `PutTelemetryRecords` | All agents |

## Operator Role — Permissions

Written for AgentCore CLI v1, which deploys through AWS CDK/CloudFormation. Account and region fields use `*`; tighten them to your account ID and region if you want a stricter policy. The policy grants no IAM write actions other than `iam:PassRole` on the execution role.

| Sid | Actions | Purpose |
|-----|---------|---------|
| AgentCoreRuntimeManagement | Runtime and endpoint create/update/delete/get/invoke, scoped to `runtime/dbopsAgents_*` | `agentcore status`, `agentcore invoke`, API cleanup |
| AgentCoreRuntimeList | `ListAgentRuntimes`, `ListMemories` (list calls cannot be resource-scoped) | `agentcore status`, `scripts/cleanup_agents.py` |
| AgentCoreMemoryManagement | Create/update/delete/get memory, scoped to `memory/dbopsAgents_*` | Shared memory resource and API cleanup |
| CloudFormationProjectStacks | Stack and change-set actions on `AgentCore-dbopsAgents-*`, `CDKToolkit`, `dbops-agentcore-role` | `agentcore deploy`, teardown, execution-role stack |
| CloudFormationList | `cloudformation:ListStacks` | Stack discovery |
| AssumeCdkBootstrapRoles | `sts:AssumeRole` on `arn:aws:iam::*:role/cdk-*` | CDK deploy, file-publishing and lookup roles |
| CdkStagingBucket | S3 get/put/list on `cdk-*` buckets | CDK asset upload |
| CdkContainerRepositories / EcrAuthToken | ECR push/pull on `cdk-*` repositories, auth token | Agent container images |
| CdkBootstrapVersion | `ssm:GetParameter` on `/cdk-bootstrap/*` | Bootstrap version check |
| PassRoleToAgentCore | `iam:PassRole` on `AgentCoreDBOpsRole`, only to `bedrock-agentcore.amazonaws.com` | Pass the execution role |
| IAMReadForValidation | `iam:GetRole` | Validate role exists before deploy |
| CloudWatchLogsForDeployment | Create log group, put resource policy | Agent log group setup |
| VPCReadForDeployment | Describe VPCs, subnets, security groups | VPC configuration validation |

CDK bootstrap (`cdk bootstrap`, once per account and region) needs broader permissions and is outside this policy. If you named the execution role something other than `AgentCoreDBOpsRole`, edit the two `arn:aws:iam::*:role/AgentCoreDBOpsRole` entries.
