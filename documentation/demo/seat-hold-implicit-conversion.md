# Demo: Implicit conversion (`usp_HoldSeat`)

[← Back to the main README](../../README.md#demo-faresearch-api)

Partners hold seats through the FareSearch booking API. After a release, seat holds on the RDS for SQL Server DB instance `dbops-infra-sqlserver` become thousands of times slower and start failing with deadlocks. AWS Ops Agent (formerly AWS DevOps Agent) investigates, finds the release that caused it, and proposes a fix for the DBA team to apply.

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

Ops Agent reports the incident, the confirmed root cause, the recommended mitigation, and the key metrics. Since 14:45 UTC, seat holds take 2.8–5.6 seconds at p50 instead of about 19 ms, and fail with SQL Server deadlock errors (1205). DB load is 21–24 average active sessions on a 4-vCPU instance. Flight search is unaffected.

![Ops Agent investigation summary with incident, root cause, and mitigation](../images/demo/seat-hold/01-summary.png)

## 2. Key metrics

The `usp_HoldSeat` `UPDATE` alone accounts for 18.2 average active sessions, and about 99% of DB load is `CXCONSUMER` wait from the parallel scans. Each worker logs 328–339 deadlock errors per window.

CPU stays at 23–30%, so the CPU alarm stays OK. Unlike the seat-map and flight-lookup scenarios, a CPU alarm alone would not catch this regression. It shows up in DB load, waits, latency, and errors.

![Key metrics and CPU and connections over time](../images/demo/seat-hold/02-kpis-and-cpu.png)

## 3. Findings and evidence

Ops Agent separates the root cause from the symptoms. It also recognizes the earlier flight-lookup bursts as a separate, resolved episode.

![CPU and connections over time, and findings and evidence](../images/demo/seat-hold/03-findings-and-evidence.png)

## 4. Root cause

The SQL Server Agent job `FareSearch release 4.16 - usp_HoldSeat` ran on its one-time schedule at 14:45:00 UTC and recreated `dbo.usp_HoldSeat` at 14:45:15. The statement is unchanged. Only the parameter types changed. Query Store flags the regression: average duration rose from 1.65 ms (72,162 runs) to 4,136 ms. With many seat holds running at once, the parallel scans cause the `CXCONSUMER` waits and the 1205 deadlocks. There are no blocking chains and almost no lock or I/O waits.

![Root cause: Release 4.16 changed usp_HoldSeat parameters to NVARCHAR, so the seat UPDATE scans instead of seeking](../images/demo/seat-hold/04-root-cause.png)

## 5. Mitigation

Ops Agent proposes steps for the DBA team to run. It applies nothing itself.

1. Confirm the column types.
2. Alter `usp_HoldSeat` back to `VARCHAR(8)` and `VARCHAR(4)`.
3. Watch the metrics for 15 minutes.

It considered scaling up and throttling the website as alternatives. As the durable fix, it recommends a release that converts the parameters to `VARCHAR` local variables, so callers that send Unicode still get an index seek.
