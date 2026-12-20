---
name: sql-server-investigation
description: Incident investigation procedures for Amazon RDS for SQL Server
  performance issues including blocking and lock contention, plan regression,
  slow or high-impact queries, and missing indexes. Use this skill when
  investigating SQL Server database latency, high CPU, blocked sessions, query
  timeouts, or read/write performance degradation. Triggers on requests like
  "investigate SQL Server blocking", "RDS SQL Server high CPU", "query timeout
  RCA", "plan regression", or "why is my SQL Server slow".
metadata:
  version: "1.1.0"
  aws-devops-agent-skills.agent-types: "Incident RCA"
  aws-devops-agent-skills.aws-services: "Amazon RDS"
  aws-devops-agent-skills.technical-domains: "Databases"
---

# SQL Server investigation

Structured troubleshooting methodology for Amazon RDS for SQL Server. Work from
the lightweight signal outward: use native AWS APIs to triage and localize the
problem, then use the MCP tools to resolve the session-, plan-, and index-level
detail those APIs cannot reach.

## Investigation workflow

Follow these steps in order for every investigation.

### Step 1: Triage — assess overall health

Always start here regardless of the reported symptom. Retrieve current values and
active alarms from native AWS APIs:

```
cloudwatch.DescribeAlarms     # active alarms on the instance
cloudwatch.GetMetricData      # CPUUtilization, DatabaseConnections,
                              # FreeableMemory, FreeStorageSpace
pi.GetResourceMetrics         # db.load — Average Active Sessions (AAS)
```

**Severity thresholds** (AAS values assume 4 vCPUs, as on `db.r7i.xlarge`; scale
them to the instance: WARNING above the vCPU count, CRITICAL above 2x vCPUs):

| Severity | Criteria |
|----------|----------|
| CRITICAL | CPU > 90% OR AAS > 8 (2x vCPUs) OR connections > 90% of max OR FreeableMemory < 1 GB |
| WARNING | CPU > 70% OR AAS > 4 (number of vCPUs) OR memory declining OR connections > 80% of max |
| INFO | All metrics within normal ranges |

### Step 2: Diagnose — identify bottleneck type

Use Database Insights to find the dominant wait over the incident window, then
route based on the wait type:

```
pi.GetResourceMetrics         # db.load grouped by wait event
pi.DescribeDimensionKeys      # top SQL by database time
```

| Dominant Wait Type | Bottleneck | Go To |
|-------------------|-----------|-------|
| CPU | Compute-bound queries | Step 3a |
| Lock / `LCK_M_*` | Blocking and locking | Step 3b |
| IO / `PAGEIOLATCH` | Storage I/O saturation | Step 3c |
| Memory / `RESOURCE_SEMAPHORE` | Memory pressure | Step 3d |
| Network / `ASYNC_NETWORK_IO` | Network saturation | Step 3e |

### Step 3: Drill down — investigate the specific area

#### 3a: CPU-bound

```
get_query_store_top_queries        # metric="cpu" — top CPU consumers with plan_ids
get_expensive_queries_from_cache   # metric="cpu" — heavy queries in plan cache
suggest_indexes                    # missing indexes causing scans
```

#### 3b: Blocking

```
get_blocking_sessions              # blocking chains and head blocker
get_slow_queries                   # long-running statements holding locks
get_query_store_wait_stats         # lock wait time by query
```

#### 3c: I/O saturation

```
cloudwatch.GetMetricData           # ReadIOPS, WriteIOPS vs provisioned limits
cloudwatch.GetMetricData           # ReadLatency, WriteLatency spikes
get_query_store_top_queries        # metric="io" — heaviest I/O queries
```

#### 3d: Memory pressure

```
cloudwatch.GetMetricData           # FreeableMemory trend over time
get_query_store_top_queries        # metric="memory" — memory-grant-heavy queries
pi.GetResourceMetrics              # db.load correlation with memory waits
```

#### 3e: Network

```
cloudwatch.GetMetricData           # NetworkReceiveThroughput, NetworkTransmitThroughput
cloudwatch.GetMetricData           # DatabaseConnections — connection churn
pi.DescribeDimensionKeys           # connected applications driving traffic
```

### Step 4: Correlate — cross-reference findings

```
get_query_store_regressed_queries  # recent regression or chronic? (MCP)
get_recent_code_changes            # procedures modified + SQL Server Agent jobs in the window (MCP)
get_procedure_definition           # current T-SQL of the offending procedure (MCP)
pi.GetResourceMetrics              # current load vs historical baseline
pi.DescribeDimensionKeys           # which users and applications contribute most load
```

When a procedure's cost per call jumped, check whether its `modify_date` or a SQL
Server Agent job run lines up with the start of the regression. Read the current
definition and name the exact anti-pattern: a function wrapped around an indexed
column, a leading `%` wildcard, or a parameter type that differs from the column
type (`CONVERT_IMPLICIT`). Name the job that shipped the change.

### Step 5: Recommend — produce actionable output

Structure the response as:

1. **Severity** — CRITICAL / WARNING / INFO with the supporting thresholds.
2. **Root cause** — one-sentence diagnosis with metric values, and the change
   (procedure, modify date, release job) that introduced it when one exists.
3. **Evidence** — specific numbers, timestamps, percentages, session IDs, SQL
   text, `plan_id`s, and regression factor where applicable.
4. **Recommendations** — ordered, most impactful first.
5. **Queries to investigate** — specific SQL statements to review.
6. **Index suggestions** — `CREATE INDEX` statements if applicable.

Keep this to the investigation. The corrected `CREATE OR ALTER PROCEDURE` statement and
the apply, verify and undo steps belong in the mitigation plan, not in the investigation
summary. Recommendations here are one line each.

## Data source boundaries

Prefer native AWS APIs for everything they expose; reserve the MCP tools for
SQL-level detail those APIs cannot reach.

Available natively through AWS APIs (prefer these):

- CloudWatch metrics — CPU, memory, storage, IOPS, latency, connections.
- Database Insights — database load, top wait events, top
  SQL by database time, active sessions.
- CloudWatch Logs — SQL Server error log, including deadlock traces (trace flags
  1204/1222).
- CloudTrail — parameter group changes, failovers, configuration modifications.

Only available through the MCP tools (direct SQL connection required) — for
example:

- The exact blocking chain and head blocker (`get_blocking_sessions`).
- Execution-plan regression history (`get_query_store_regressed_queries`).
- Top resource-consuming queries with plan_ids (`get_query_store_top_queries`).
- Queries and plans from the cache (`get_expensive_queries_from_cache`,
  `get_query_plan_from_cache`).
- Live missing-index recommendations and existing index usage
  (`suggest_indexes`, `get_index_usage`).
