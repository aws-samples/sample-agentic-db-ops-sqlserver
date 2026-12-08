# Tool reference

## Health metrics thresholds

Host metrics are read by the AWS Ops Agent (formerly AWS DevOps Agent) natively (CloudWatch and Database
Insights); they are not MCP tools. Use these thresholds during triage.
AAS thresholds assume 4 vCPUs (`db.r7i.xlarge`): Warning above the vCPU count,
Critical above 2x the vCPU count.

| Metric | Normal | Warning | Critical | Source |
|--------|--------|---------|----------|--------|
| CPU Utilization | < 70% | 70 to 90% | > 90% | CloudWatch |
| Database Load (AAS) | <= 4 | > 4 to 8 | > 8 | Database Insights |
| Connections | <= 80% of max | > 80 to 90% of max | > 90% of max | CloudWatch |
| Freeable Memory | > 2 GB | 1 to 2 GB | < 1 GB | CloudWatch |
| Free Storage | > 20% | 10 to 20% | < 10% | CloudWatch |
| Read/Write Latency | < 5 ms | 5 to 20 ms | > 20 ms | CloudWatch |

## Tool parameters

These are the MCP query tools the agent calls for SQL-level detail.

| Tool | Key Parameter | Default | Usage |
|------|--------------|---------|-------|
| `get_query_store_top_queries` | `metric` | `"cpu"` | Sort by: `"cpu"`, `"duration"`, `"io"`, `"memory"` |
| `get_query_store_top_queries` | `top_n` | 10 | Number of results to return |
| `get_slow_queries` | `threshold_seconds` | 5 | Minimum elapsed time to qualify |
| `get_expensive_queries_from_cache` | `metric` | `"cpu"` | Sort by: `"cpu"`, `"reads"`, `"duration"` |
| `suggest_indexes` | `table_name` | None | Optional filter to specific table |
| `get_recent_code_changes` | `hours_back` | 24 | Window for modified procedures and SQL Server Agent job runs |
| `get_procedure_definition` | `procedure_name` | (required) | Schema-qualified name, for example `dbo.usp_GetSeatMap` |
| `send_email_notification` | `severity` | `"INFO"` | `"INFO"`, `"WARNING"`, `"CRITICAL"` |

## Wait event categories

| Wait Category | Common Waits | Indicates |
|--------------|-------------|-----------|
| CPU | SOS_SCHEDULER_YIELD, CXPACKET | Compute-bound workload |
| Lock | LCK_M_X, LCK_M_S, LCK_M_U | Blocking between sessions |
| IO | PAGEIOLATCH_SH, PAGEIOLATCH_EX, WRITELOG | Storage bottleneck |
| Memory | RESOURCE_SEMAPHORE, CMEMTHREAD | Memory pressure |
| Network | ASYNC_NETWORK_IO | Client not consuming results fast enough |
