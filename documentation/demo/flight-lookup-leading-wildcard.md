# Demo: Leading wildcard (`usp_FindSeatsByFlight`)

[← Back to the main README](../../README.md#demo-faresearch-api)

CPU on the RDS for SQL Server DB instance `dbops-infra-sqlserver` keeps saturating whenever fare-search traffic rises. AWS Ops Agent (formerly AWS DevOps Agent) investigates the recurring CPU alarms, finds the release that caused them, and proposes a fix for the DBA team to apply.

| | |
|---|---|
| **Application** | FareSearch-FlightLookup, flight search (`GET /api/v1/flights`) |
| **Stored procedure** | `dbo.usp_FindSeatsByFlight` on `dbo.SeatInventory` (6.2 million rows) |
| **Change that caused it** | Release 4.13 (FS-2318) let travelers search without the airline code, for example `1042`, by filtering on `s.FlightNumber LIKE '%' + @Flight` |
| **Effect** | With a leading wildcard, SQL Server can't seek on `IX_SeatInventory_Flight_Departure`. Every call reads the whole index: about 48,000 logical reads and 560 ms of CPU. |
| **Fix** | Release 4.13.1 resolves the full flight number in the small `dbo.FlightSchedule` table first, then seeks `dbo.SeatInventory` by exact number. The search-by-number feature still works. |

## Architecture

![Architecture diagram showing AWS Ops Agent investigating Amazon RDS for SQL Server through Amazon Bedrock AgentCore Gateway](../images/devops-agent-architecture.png)

## 1. Investigation summary

Ops Agent reports the incident, the confirmed root cause, and the recommended mitigation. CPU jumps from about 4% to 88–95% whenever fare-search-api connections rise to 65–70. All load is CPU wait, with no blocking or I/O waits.

![Ops Agent investigation summary with incident, root cause, and mitigation](../images/demo/flight-lookup/01-summary.png)

## 2. Symptoms and findings

CPU rises and falls with connections, and the CPU alarm fires on each peak. Ops Agent links the recurring saturation to Release 4.13. It also notes an earlier episode caused by `UPPER()` in `usp_GetSeatMap`, and lists the facts it could not confirm.

![CPU and connections over time, and findings and evidence](../images/demo/flight-lookup/02-cpu-connections-and-findings.png)

## 3. Root cause

The procedure's cached plan was created in the same second that the SQL Server Agent release job finished. One statement, the `SeatInventory` `SELECT` with `LIKE '%' + @Flight`, accounts for more than 99% of DB load, and almost all of it comes from FareSearch-FlightLookup.

![Root cause: Release 4.13 made usp_FindSeatsByFlight scan the index on every call](../images/demo/flight-lookup/03-root-cause.png)

## 4. Mitigation plan and alternatives

Ops Agent proposes Release 4.13.1 and explains why it rejected scaling up, throttling fare-search-api, and adding an index on a computed column. It also gives an emergency fallback and lists what it couldn't confirm. The plan has five phases: prepare, pre-validate, apply, post-validate, and rollback. The DBA team applies each step.

![Mitigation plan for Release 4.13.1 with alternatives and phases](../images/demo/flight-lookup/04-mitigation-plan.png)

## 5. Step 3: Apply

Deploy Release 4.13.1 as a SQL Server Agent job. `CREATE OR ALTER` keeps the `fareweb_app` permissions and replaces the cached plan right away.

![Step 3: CREATE OR ALTER PROCEDURE usp_FindSeatsByFlight with a FlightSchedule lookup and index seek](../images/demo/flight-lookup/05-step3-apply-fix.png)

## 6. Prevent it from happening again

Ops Agent writes a code change specification: keep the 4.13.1 rewrite in source control, and add a pre-release plan check that rejects index scans, leading wildcards, and functions on indexed columns. This is the second regression of this kind in two days (4.12 `UPPER()`, then 4.13 leading wildcard).

![Code change specification and key metrics: peak CPU, DB load, CPU and reads per call](../images/demo/flight-lookup/06-code-change-spec-and-kpis.png)
