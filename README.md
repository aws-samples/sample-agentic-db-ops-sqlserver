# AI-driven database investigation for Amazon RDS for SQL Server

![License](https://img.shields.io/badge/license-MIT-green) ![Python](https://img.shields.io/badge/python-3.10+-blue)

> [!TIP]
> **Hands-on workshop:** [Autonomous DBOps: Agentic AI for maintaining Amazon RDS for SQL Server](https://catalog.us-east-1.prod.workshops.aws/workshops/f6253975-1dff-4fb1-99ea-10946f39b868/en-US)\
> Build and run these agents step by step in AWS Workshop Studio.

## Demo: FareSearch API

FareSearch API is a sample airline booking application used in the demos. Travelers search for flights and view seat maps, and partners hold seats through a booking API. Every call runs a stored procedure against the same table, `dbo.SeatInventory` (6.2 million rows), on an RDS for SQL Server DB instance, and uses the same index, `IX_SeatInventory_Flight_Departure`. In each scenario, a release adds one T-SQL anti-pattern that turns an index seek into an index scan. DevOps Agent starts from the CloudWatch alarm, finds the release and the query that caused it, and proposes a fix for the DBA team to apply.

![FareSearch API demo: usp_HoldSeat before and after the implicit conversion fix](documentation/images/demo/faresearch-demo-implicit-conversion.png)

The diagram shows the seat-hold scenario. A partner holds seat 14C on flight RA1042 through `POST /api/v1/holds`, and FareSearch API calls `usp_HoldSeat`. Release 4.16 (FS-2355) declared the parameters as `NVARCHAR` while the columns are `VARCHAR`. SQL Server adds `CONVERT_IMPLICIT` on the column, so the `UPDATE` scans the index: 49,114 reads and 468 ms of CPU per call. Under concurrent holds, the parallel scans cause `CXCONSUMER` waits and deadlocks. Fix 4.16.1 restores `VARCHAR`, and the query seeks again at about 5 reads per call. The other two scenarios follow the same pattern with a different defect.

| Scenario | Situation | Anti-pattern | Logical reads per call (before → after) | Walkthrough |
|---|---|---|---|---|
| Seat map (`usp_GetSeatMap`) | A traveler types the flight number in lowercase, for example `ra1042`. A release wraps the indexed column in `UPPER()`, and CPU crosses the 80% alarm during a fare sale. | Function on an indexed column | ~49,000 → ~5 | [View the investigation](documentation/demo/seat-map-upper.md) |
| Flight lookup (`usp_FindSeatsByFlight`) | A traveler searches by flight number without the airline code, for example `1042`. A release matches it with `LIKE '%' + @Flight`. | Leading wildcard | ~48,300 → ~5 | [View the investigation](documentation/demo/flight-lookup-leading-wildcard.md) |
| Seat hold (`usp_HoldSeat`) | A partner holds a seat through the booking API. A release changes the parameters to `NVARCHAR` while the columns are `VARCHAR`, so the `UPDATE` scans the index and seat holds start failing with deadlocks. | Implicit conversion | ~49,100 → ~5 | [View the investigation](documentation/demo/seat-hold-implicit-conversion.md) |

## How the agents investigate

In each demo scenario, the agent finds the root cause by correlating several sources: Amazon CloudWatch metrics, Amazon CloudWatch Database Insights, logs, and SQL Server dynamic management views (DMVs) such as blocking sessions, Query Store, and execution plans. This sample shows two deployment options for AI agents that read these sources and report a root cause with recommended fixes: a managed option that uses AWS DevOps Agent, and a custom multi-agent system that you build and run on Amazon Bedrock AgentCore. Both options use the same SQL Server query performance tools.

In both deployment options in this repository, the SQL tools only read DMVs and Query Store and don't change your database. The only action the tools take is sending optional email notifications through Amazon Simple Notification Service (Amazon SNS).

## Choose a deployment option

| Option | Choose this option if you want to | Deployment guide |
|---|---|---|
| [AWS DevOps Agent](#aws-devops-agent-for-amazon-rds-for-sql-server) | Use a managed agent that starts investigations from CloudWatch alarms or from chat | [Deploy with AWS DevOps Agent](deployment/devops-agent/README.md) |
| [Custom multi-agent system](#custom-multi-agent-system-on-amazon-bedrock-agentcore) | Run and customize your own Strands agents on Amazon Bedrock AgentCore | [Deploy to AgentCore Runtime](deployment/agentcore/README.md) |

## AWS DevOps Agent for Amazon RDS for SQL Server

This option connects [AWS DevOps Agent](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent.html) to Amazon RDS for SQL Server.

- **Built-in telemetry** – DevOps Agent reads CloudWatch metrics, Database Insights, Amazon CloudWatch Logs, and AWS CloudTrail without additional setup.
- **SQL Server data** – For blocking chains, Query Store, plan cache, and index usage, DevOps Agent calls custom Model Context Protocol (MCP) tools. The tools run in an AWS Lambda function behind [Amazon Bedrock AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html).
- **Agent skill** – A skill defines the investigation steps, severity thresholds, and report format.
- **Alarm-triggered investigations** – CloudWatch alarms on the DB instance start investigations automatically. You can also ask questions in chat.

![Architecture diagram showing AWS DevOps Agent investigating Amazon RDS for SQL Server through Amazon Bedrock AgentCore Gateway](documentation/images/devops-agent-architecture.png)

### How it works

1. A CloudWatch alarm invokes the webhook executor Lambda function, which starts an investigation in DevOps Agent. An on-call engineer can also start an investigation by asking a question in chat.
2. DevOps Agent loads the `sql-server-investigation` skill, which sets the investigation steps, thresholds, and report format.
3. DevOps Agent reads CloudWatch metrics, Database Insights, CloudWatch Logs, and CloudTrail through the Agent Space IAM role.
4. When it needs SQL Server data, DevOps Agent calls tools through AgentCore Gateway. The `dbops-query-tools` Lambda function retrieves database credentials from AWS Secrets Manager and runs T-SQL queries against the DB instance on port 1433 from a private subnet.
5. DevOps Agent reports the root cause and recommended fixes in the DevOps Agent web app. If you connect DevOps Agent to Slack, ServiceNow, or PagerDuty, it also sends findings there. You can escalate to AWS Support from the investigation.

### Resources created

One AWS CloudFormation stack, [`dbops-devops-agent.yaml`](deployment/devops-agent/dbops-devops-agent.yaml), creates the following resources.

| Resource | Description |
|---|---|
| `dbops-query-tools` Lambda function | Runs in your VPC and provides 13 tools: 12 SQL Server diagnostic tools (blocking, slow queries, Query Store, plan cache, index usage, and index suggestions) and 1 tool that sends email notifications through Amazon SNS. |
| `dbops-webhook-executor` Lambda function | Receives a CloudWatch alarm and sends an HMAC-signed request to the Agent Space webhook. |
| `dbops-mcp-gateway` AgentCore gateway | Exposes the query tools as an MCP server with IAM (SigV4) authentication. |
| Agent Space (`sql-server-dbops` by default) | The DevOps Agent workspace, with the operator web app, the AWS account association, and the MCP tool registration. |
| `dbops-devops-agent-webhook` secret | Stores the webhook URL and HMAC key. The stack creates it with placeholder values that you replace. |
| CloudWatch alarms | Three demo alarms: `dbops-demo-HighCPU`, `dbops-demo-HighConnections`, and `dbops-demo-HighReadLatency`. |
| IAM roles and Lambda layer | Permissions for DevOps Agent, the gateway, and the Lambda functions, and a layer with the `pymssql` SQL Server driver. |

You upload the [`sql-server-investigation`](deployment/devops-agent/skills/sql-server-investigation) skill and the [`AGENTS.md`](deployment/devops-agent/AGENTS.md) agent instructions to the Agent Space separately, so you can update them without redeploying the stack.

### Get started

**Prerequisites**

- An AWS account and an AWS Region where AWS DevOps Agent is available
- AWS Command Line Interface (AWS CLI) version 2
- `jq`, `zip`, and Python 3

Clone the repository:

```bash
git clone https://github.com/aws-samples/sample-agentic-db-ops-sqlserver.git
cd sample-agentic-db-ops-sqlserver/deployment/devops-agent
```

Then follow the [AWS DevOps Agent deployment guide](deployment/devops-agent/README.md), which walks you through these steps:

1. Deploy the base infrastructure from [`templates/infrastructure.yaml`](templates/infrastructure.yaml). This template creates a VPC, an RDS for SQL Server DB instance, a database secret, an SNS topic, and a Windows bastion host. If you already have these resources, you can enter their values in `parameters.json` instead.
2. Deploy the DevOps Agent stack.
3. Upload the investigation skill and the agent instructions.
4. Create the webhook credentials in the DevOps Agent console.
5. Verify the setup with an alarm-triggered investigation and a question in chat.

To simulate a blocking incident, run [`run_blocking_demo.ps1`](deployment/devops-agent/run_blocking_demo.ps1) from the bastion host. The script creates a blocking chain and raises the connection count above the `dbops-demo-HighConnections` alarm threshold, which starts an investigation.

To delete the resources, see [Cleanup](deployment/devops-agent/README.md#cleanup).

> **Tip:** To follow the principle of least privilege, store credentials in the database secret for a SQL Server login that has only the `VIEW SERVER STATE` and `VIEW DATABASE STATE` permissions. This login can't modify data, change the schema, or end sessions.

## Custom multi-agent system on Amazon Bedrock AgentCore

The MCP tools that DevOps Agent calls come from a larger tool library in this repository. The library covers database health, query performance, security audit, data lifecycle, and orchestration. The DevOps Agent option uses the 13 query performance tools in [`query_performance_tools.py`](db-engines/sql-server/tools/query_performance_tools.py), packaged as a Lambda function behind AgentCore Gateway.

You can also run the full library as a multi-agent system that you control. Five [Strands Agents](https://github.com/strands-agents/sdk-python) agents with 70 tools run on [Amazon Bedrock AgentCore Runtime](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html), and you invoke them with the `agentcore` CLI or from your own code. Choose this option to customize agent behavior, add tools, or generate reports outside DevOps Agent. You don't need it for the DevOps Agent option. To deploy it, follow the [AgentCore deployment guide](deployment/agentcore/README.md).

| | AWS DevOps Agent | Custom multi-agent system |
|---|---|---|
| Runs the investigation | AWS DevOps Agent (managed) | Your Strands agents on AgentCore Runtime |
| Starts an investigation | CloudWatch alarm or chat in the web app | `agentcore invoke` command or the AgentCore Runtime API |
| SQL Server tools | 13 query performance tools through AgentCore Gateway | 70 tools across 5 agents |
| Investigation logic | Agent skill (`SKILL.md`) | Agent system prompts and the Supervisor agent |
| Cross-session memory | Not configured by this sample | AgentCore Memory with semantic and summarization strategies |

The agents query DMVs, CloudWatch, Database Insights, CloudTrail, and Amazon RDS APIs. They share [AgentCore Memory](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html) across sessions: the [semantic strategy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/semantic-memory-strategy.html) stores operational facts, and the [summary strategy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/summary-strategy.html) keeps investigation history. The agents run in private subnets with least-privilege IAM permissions and emit OpenTelemetry traces (through `strands-agents[otel]`) for AgentCore observability.

### Agents

| Agent | Tools | Data sources | What it covers | Example tools |
|---|---|---|---|---|
| [Database Health](db-engines/sql-server#database-health-tools-14) | 14 | CloudWatch, Database Insights | CPU, memory, connections, wait events, IOPS, and latency | `get_database_load`, `get_wait_events`, `get_cpu_utilization` |
| [Query Performance](db-engines/sql-server#query-performance-tools-13) | 13 | SQL Server DMVs, Query Store | Slow queries, blocking, missing indexes, and plan regressions | `get_query_store_top_queries`, `get_blocking_sessions`, `suggest_indexes` |
| [Security Audit](db-engines/sql-server#security-audit-tools-8) | 8 | CloudWatch Logs, CloudTrail, Amazon RDS API | Failed logins, encryption status, and configuration changes | `check_tde_status`, `get_failed_login_attempts`, `check_rds_security_settings` |
| [Data Lifecycle](db-engines/sql-server#data-lifecycle-tools-25) | 25 | SQL Server DMVs, CloudWatch, Amazon RDS API | Table sizes, backups, TempDB, index fragmentation, and storage growth | `analyze_tempdb_bottleneck`, `recommend_storage_upgrade`, `get_table_sizes` |
| [Supervisor](db-engines/sql-server#supervisor-tools-10) | 10 | The four agents above | Routes requests, correlates findings, and generates daily reports | `invoke_health_check`, `generate_daily_report`, `invoke_custom_agent_query` |

### Architecture

```mermaid
flowchart TB
    User[DBA or operator] --> Supervisor((Supervisor agent))

    subgraph Agents[Specialized agents]
        Health[Database Health agent]
        Performance[Query Performance agent]
        Security[Security Audit agent]
        Lifecycle[Data Lifecycle agent]
    end

    subgraph Health_Data[Health monitoring]
        PI1[Database Insights]
        CW1[CloudWatch]
    end

    subgraph Performance_Data[Performance analysis]
        PI2[Database Insights]
        SQL1[SQL Server DMVs]
    end

    subgraph Security_Data[Security tracking]
        CW2[CloudWatch Logs]
        CT[CloudTrail]
    end

    subgraph Lifecycle_Data[Data management]
        SQL3[SQL Server DMVs]
        RDS[Amazon RDS APIs]
    end

    Supervisor --> Agents
    Health --> Health_Data
    Performance --> Performance_Data
    Security --> Security_Data
    Lifecycle --> Lifecycle_Data
    Supervisor --> SNS[Amazon SNS notifications]
    Agents --> MEM[AgentCore Memory]
    Supervisor --> MEM

    style Supervisor fill:#93C5FD
    style Health fill:#93C5FD
    style Performance fill:#93C5FD
    style Security fill:#93C5FD
    style Lifecycle fill:#93C5FD
    style MEM fill:#93C5FD
    style Agents fill:#F8F9FA
    style Health_Data fill:#F8F9FA
    style Performance_Data fill:#F8F9FA
    style Security_Data fill:#F8F9FA
    style Lifecycle_Data fill:#F8F9FA
    style SNS fill:#F8F9FA
```

### How the agents work

1. You invoke an agent with `agentcore invoke --agent <name>`.
2. The Supervisor agent calls one or more specialized agents through the AgentCore Runtime `InvokeAgentRuntime` API.
3. The specialized agents run their tools against SQL Server and AWS APIs.
4. The foundation model in Amazon Bedrock analyzes the tool output and decides the next step.
5. AgentCore Memory extracts facts from the session and stores a session summary.
6. In later sessions, the agents retrieve earlier findings from memory instead of running the tools again.

### Memory

All agents share one AgentCore Memory resource with two strategies:

- **Semantic strategy** – Extracts and stores facts from every agent session, for example "CPU utilization reached 87% at 14:30 UTC." Any agent can recall these facts without running its tools again.
- **Summary strategy** – Condenses each investigation session into a summary that later sessions can retrieve.

The deployment script `deployment/agentcore/deploy.sh` creates the memory resource by running `scripts/setup_memory.py`. Each agent connects to it through the `MEMORY_ID` environment variable.

```
Session 1: The Database Health agent finds CPU utilization at 87%
    │
    ▼
Semantic strategy stores: "CPU utilization reached 87% at 14:30 UTC"
Summary strategy stores:  "Investigated CPU spike; found correlation with blocking queries"
    │
    ▼
Session 2: You ask the Supervisor agent "What happened today?"
    │
    ▼
The Supervisor agent recalls the CPU finding and the session summary without running the tools again
```

## Contributing

We welcome contributions such as:

- Additional tools for existing agents
- Support for other database engines
- Improved memory strategies
- CloudFormation template enhancements

See [CONTRIBUTING](CONTRIBUTING.md) for details.

## Disclaimer

This is sample code for educational purposes only. It should not be used in production accounts, on production workloads, or on production data. Assess the security of this solution before deploying it. AWS code samples are provided "as is" without warranty of any kind, either expressed or implied. These examples are intended to help customers use AWS services in their applications and should be thoroughly tested, secured, and optimized according to your organization's security standards and policies before any production use.

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information about reporting security issues. See [SECURITY](SECURITY.md) for recommendations about hardening the bastion host and the Amazon S3 backup bucket.

## License

This sample is licensed under the MIT License. See the [LICENSE](LICENSE) file.
