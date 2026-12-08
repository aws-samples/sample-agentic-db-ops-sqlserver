# Demo: Function on an indexed column (`usp_GetSeatMap`)

[← Back to the main README](../../README.md#demo-faresearch-api)

During a fare sale, a CloudWatch alarm fires for high CPU on the RDS for SQL Server DB instance `dbops-infra-sqlserver`. AWS Ops Agent (formerly AWS DevOps Agent) investigates the alarm, finds the release that caused it, and proposes a fix for the DBA team to apply.

| | |
|---|---|
| **Application** | FareSearch API, seat map (`GET /api/v1/seatmap`) |
| **Stored procedure** | `dbo.usp_GetSeatMap` on `dbo.SeatInventory` (6.2 million rows) |
| **Change that caused it** | Release 4.12 (FS-2291) changed the filter to `UPPER(s.FlightNumber) = UPPER(@FlightNumber)` |
| **Effect** | The index seek became a parallel index scan: about 49,000 logical reads per call instead of about 6 |
| **Fix** | Compare the column directly (`s.FlightNumber = @FlightNumber`). The column collation is already case-insensitive. |

## Architecture

![Architecture diagram showing AWS Ops Agent investigating Amazon RDS for SQL Server through Amazon Bedrock AgentCore Gateway](../images/devops-agent-architecture.png)

## 1. Investigation summary

Ops Agent reports the incident, the confirmed root cause, the recommended mitigation, and the key metrics on one page.

![Ops Agent investigation summary with root cause, mitigation, and KPIs](../images/demo/seat-map/01-summary.png)

## 2. Symptoms

CPU climbed from about 4% to 98%, DB load reached 10.9 average active sessions on a 4-vCPU instance, and seat-map calls became about 5 times slower.

![Symptoms: CPU alarm, DB load spike, and slower seat-map calls](../images/demo/seat-map/02-symptoms.png)

![CPU, DB load, and connections over time on dbops-infra-sqlserver](../images/demo/seat-map/03-cpu-dbload-connections.png)

## 3. Findings and evidence

Ops Agent separates the root cause from the plan regression it caused and from the symptoms.

![Findings and evidence: root cause, cause, and symptoms](../images/demo/seat-map/04-findings-and-evidence.png)

## 4. Root cause

A SQL Server Agent job deployed Release 4.12, which wrapped the indexed `FlightNumber` column in `UPPER()`. CPU was already high before the fare-sale traffic arrived. The traffic only pushed the regressed query past the 80% alarm.

![Root cause: Release 4.12 rewrote usp_GetSeatMap with a non-sargable UPPER predicate](../images/demo/seat-map/05-root-cause.png)

## 5. Mitigation

### Recommended fix and alternatives

Ops Agent recommends restoring a seekable predicate and explains why it rejected scaling up, throttling the API, and adding a computed column.

![Mitigation reasoning and alternatives](../images/demo/seat-map/06-mitigation-reasoning.png)

### Mitigation plan

The plan has five phases: prepare, pre-validate, apply, post-validate, and rollback. Ops Agent proposes each step, and the DBA team applies it.

![Mitigation phases: prepare, pre-validate, apply, post-validate, rollback](../images/demo/seat-map/07-mitigation-phases.png)

### Step 1: Prepare

Save the current procedure definition as the rollback script and find the release job.

![Step 1: save the current definition and identify the release job](../images/demo/seat-map/08-step1-prepare.png)

### Step 3: Apply

Alter `usp_GetSeatMap` to compare the column directly, then recompile it.

![Step 3: ALTER PROCEDURE usp_GetSeatMap with a sargable predicate and sp_recompile](../images/demo/seat-map/09-step3-apply-fix.png)

## 6. Prevent it from happening again

Ops Agent writes a code change specification: fix the release source, and add a pre-release plan check that blocks a release when a seek turns into a scan or logical reads per call grow more than 10 times.

![Code change specification with acceptance criteria](../images/demo/seat-map/10-code-change-spec.png)
