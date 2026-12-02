# Demo: Implicit conversion (`usp_HoldSeat`)

[← Back to the main README](../../README.md#demo-faresearch-api)

Partners hold seats through the FareSearch booking API. After a release, seat holds on the RDS for SQL Server DB instance `dbops-infra-sqlserver` become thousands of times slower and start failing with deadlocks. AWS DevOps Agent investigates, finds the release that caused it, and proposes a fix for the DBA team to apply.

| | |
|---|---|
| **Application** | FareSearchAPI, partner seat hold (`POST /api/v1/holds`) |
| **Stored procedure** | `dbo.usp_HoldSeat` on `dbo.SeatInventory` (6.2 million rows) |
| **Change that caused it** | Release 4.16 (FS-2355) changed the parameters to `@FlightNumber NVARCHAR(8)` and `@SeatNumber NVARCHAR(4)` to accept Unicode input from a new partner booking API. The columns are `VARCHAR`. |
| **Effect** | SQL Server converts every column value (`CONVERT_IMPLICIT`), so the single-row `UPDATE` changes from an index seek on `IX_SeatInventory_Flight_Departure` to a parallel index scan: about 48,800 logical reads per call. Average duration went from 1.65 ms to about 4,300 ms (about 2,500 times slower). |
| **Fix** | Release 4.16.1 restores `VARCHAR(8)` and `VARCHAR(4)` so the parameters match the columns. The `UPDATE` seeks again at about 5 reads per call. |

## Architecture

![usp_HoldSeat before and after the implicit conversion fix](../images/demo/faresearch-demo-implicit-conversion.png)

## 1. Investigation summary

DevOps Agent reports the incident, the confirmed root cause, the recommended mitigation, and the key metrics. Since 14:45 UTC, seat holds take 2.8–5.6 seconds at p50 instead of about 19 ms, and fail with SQL Server deadlock errors (1205). DB load is 21–24 average active sessions on a 4-vCPU instance. Flight search is unaffected.

![DevOps Agent investigation summary with incident, root cause, and mitigation](../images/demo/seat-hold/01-summary.png)

## 2. Key metrics

The `usp_HoldSeat` `UPDATE` alone accounts for 18.2 average active sessions, and about 99% of DB load is `CXCONSUMER` wait from the parallel scans. Each worker logs 328–339 deadlock errors per window.

CPU stays at 23–30%, so the CPU alarm stays OK. Unlike the seat-map and flight-lookup scenarios, a CPU alarm alone would not catch this regression. It shows up in DB load, waits, latency, and errors.

![Key metrics and CPU and connections over time](../images/demo/seat-hold/02-kpis-and-cpu.png)

## 3. Findings and evidence

DevOps Agent separates the root cause from the symptoms. It also recognizes the earlier flight-lookup bursts as a separate, resolved episode.

![CPU and connections over time, and findings and evidence](../images/demo/seat-hold/03-findings-and-evidence.png)

## 4. Root cause

The SQL Server Agent job `FareSearch release 4.16` ran on its one-time schedule at 14:45:00 UTC and recreated `dbo.usp_HoldSeat` at 14:45:15. The statement is unchanged. Only the parameter types changed. Query Store flags the regression: average duration rose from 1.65 ms (72,162 runs) to 4,136 ms. With many seat holds running at once, the parallel scans cause the `CXCONSUMER` waits and the 1205 deadlocks. There are no blocking chains and almost no lock or I/O waits.

![Root cause: Release 4.16 changed usp_HoldSeat parameters to NVARCHAR, so the seat UPDATE scans instead of seeking](../images/demo/seat-hold/04-root-cause.png)

## 5. Mitigation plan

DevOps Agent writes a plan for the DBA team to run by hand on `dbops-infra-sqlserver`, database `DBOpsLab`. It applies nothing itself. The fix is a stored procedure rollback inside SQL Server, no AWS API can make it, and the agent's database tools are read-only.

### What the agent read before proposing the fix

- **Query Store:** `usp_HoldSeat` went from 1.648 ms average (72,162 executions) to 4,285 ms (5,306 executions), about 2,600 times slower. The new statement was first compiled at 14:45:15 with `nvarchar(8)` and `nvarchar(4)` parameters, and its plan changed from an index seek to an index scan on `IX_SeatInventory_Flight_Departure`.
- **Plan cache:** the cached procedure is the 4.16 version, at about 48,800 logical reads per execution.
- **Index usage:** `IX_SeatInventory_Flight_Departure` shows 188,581 user scans, where a one-row update should cause almost none.
- **Application log:** seat holds take 4.5–5.6 s at p50 and 10.9–13.4 s at p95, with 328–339 deadlock errors (1205) per worker window. Flight search stays at 1–2 ms.

### Why a rollback instead of a forced plan

Forcing the old seek plan with `sp_query_store_force_plan` won't work. The parameter types changed, so the statement got a new `query_id`, and the old plan belongs to the old one. Rolling back to the previous parameter types makes the predicate sargable again.

### Steps

1. **Prepare (read only).**
   - Confirm that `FlightNumber` and `SeatNumber` in `dbo.SeatInventory` are `varchar(8)` and `varchar(4)`. If they are already `nvarchar`, stop, because the cause is something else.
   - Get the pre-4.16 statement text from Query Store.
   - Save the current 4.16 definition as the undo script.
2. **Check the release job.** If the SQL Server Agent job `FareSearch release 4.16.1 - usp_HoldSeat` is still scheduled and would redeploy the `NVARCHAR` version, disable it before step 3.
3. **Apply the fix.** Roll `dbo.usp_HoldSeat` back to `@FlightNumber VARCHAR(8)` and `@SeatNumber VARCHAR(4)`, leaving the body unchanged.
   - Use `ALTER PROCEDURE` rather than drop and create, so the `GRANT EXECUTE` to `fareweb_app` stays in place.
   - Run it with `SET LOCK_TIMEOUT 30000`, because the alter waits for running calls to finish.
   - Callers that send Unicode keep working. SQL Server now converts the value at the parameter instead of at the column.
4. **Watch for 15 minutes.** The fix has worked when all of these hold:
   - Query Store shows a new query with an index seek, at fewer than 100 logical reads per execution.
   - DB load falls below 4 average active sessions, and `CXCONSUMER` waits disappear.
   - Seat holds return to under 50 ms at p50 and under 100 ms at p95, with no 1205 errors.

   Undo step 3 only if these readings get worse than they were under 4.16.

### Alternatives considered

| Alternative | Why it isn't the main fix |
|---|---|
| Scale up to db.r7i.2xlarge (8 vCPU) | Higher SQL Server license cost and a reboot on a Single-AZ instance. Every hold still scans the index. |
| Throttle the website or seat holds | Slow holds become rejected bookings during a sale, and the scan stays. |
| Set `max degree of parallelism` to 1 | Removes the `CXCONSUMER` waits and the parallel deadlocks, but each hold still reads about 49,000 pages, and it affects every workload on the instance. Use it only as a temporary measure if step 3 can't be applied. |

### Advice beyond this incident

- Add a CloudWatch alarm on `DBLoad`, for example above 8 average active sessions for 3 of 5 minutes. `CPUUtilization` missed this regression because it was bound by waits, not CPU.
- Give `dbops-infra-sqlserver-cpu-alarm` more than one evaluation period, so it stops flapping.
- Add a pre-release check to the FareSearch release jobs that compares each new procedure's logical reads with Query Store.
