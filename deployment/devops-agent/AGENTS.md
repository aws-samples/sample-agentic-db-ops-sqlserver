Agent Type: Investigation (INCIDENT_RCA)

# Investigation Agent Instructions

## SQL Server Investigations

When investigating issues involving SQL Server or RDS SQL Server instances, always
use the `sql-server-investigation` skill.

### Triggers

Apply this skill when the investigation involves any of the following:

- SQL Server or MSSQL database instances
- RDS SQL Server (any edition)
- High CPU, query timeouts, or performance issues on SQL Server
- Blocking, deadlocks, or lock contention
- Query performance degradation or regressions

### Why

The `sql-server-investigation` skill provides SQL Server-specific diagnostic
capabilities including:

- DMV analysis (`sys.dm_exec_requests`, `sys.dm_tran_locks`, `sys.dm_os_waiting_tasks`)
- Blocking chain identification
- Wait event interpretation (LCK_M_IX, LCK_M_X, LCK_M_S, CXPACKET, etc.)
- Query Store and execution plan analysis
- Extended Events (XEL) file parsing

These capabilities go beyond generic AWS observability tools and provide deeper root
cause analysis for SQL Server-specific issues.

## This environment

- The database is `TravelHub` on the RDS for SQL Server instance `dbops-infra-sqlserver`.
- The FareSearch API calls `dbo.usp_GetSeatMap`, `dbo.usp_FindSeatsByFlight` and
  `dbo.usp_HoldSeat`. Its releases are SQL Server Agent jobs named
  `FareSearch release <version> - <procedure>` and are recorded in
  `dbo.FareSearchReleaseLog`.
- When a procedure's cost per call jumps, use `get_recent_code_changes` and
  `get_procedure_definition` to name the release, the job and the exact anti-pattern.
- Every investigation ends with a summary, including an instance-level alarm such as
  high CPU. Write it in this shape, short enough to read without scrolling:
  - **Incident**: the symptom with its numbers and the alarm, two sentences at most.
  - **Root cause**: one or two sentences naming each procedure, its release and the
    anti-pattern. When several procedures regressed, one line each.
  - **Evidence**: three to five bullets with the key numbers.
  - **Mitigation**: one line saying a fix is proposed and not applied.
- The summary is not the mitigation plan. Leave the T-SQL fix, the apply steps and the
  verify and undo steps to the mitigation plan. Do not repeat raw tool output, and leave
  out ARNs and account IDs.
