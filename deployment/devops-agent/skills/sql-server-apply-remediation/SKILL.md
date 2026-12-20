---
name: sql-server-apply-remediation
description: Applies the fix from a SQL Server investigation's mitigation plan by sending it to
  the remote agent dbops_action_agent, which asks a person to approve it (in the email or in
  the chat with an approval ID) and then runs it. Use this skill when the user asks to apply, run or carry out a mitigation plan or a
  recommended fix for RDS SQL Server, for example "apply the mitigation plan for investigation
  <title>", or says a request REQ-... is approved.
metadata:
  version: "3.2.0"
  aws-devops-agent-skills.agent-types: "Generic"
  aws-devops-agent-skills.aws-services: "Amazon RDS"
  aws-devops-agent-skills.technical-domains: "Databases"
---

# Apply a SQL Server remediation

The remote agent `dbops_action_agent` (the Lab 1 Action Agent on AgentCore Runtime) applies
every database change. It stores each change as an approval request in DynamoDB and emails a
notification with approve and reject links. The operator approves either in that email or
here in the chat with an approval ID (APR-...) generated on the SRE dashboard. The remote
agent runs the SQL with `execute_sql` only after the request is approved. Do not call `apply_procedure_fix`, and never tell the operator
to run the SQL by hand.

## Steps

1. **Read the plan.** Open the investigation's mitigation plan and take its root cause and
   its corrected T-SQL (the complete `CREATE OR ALTER PROCEDURE` statement). If the plan has
   no T-SQL, write it from the root cause and the current definition
   (`get_procedure_definition`). Change only what the root cause names.
2. **Baseline.** Record the procedure's average logical reads per call
   (`get_expensive_queries_from_cache`) and the instance CPU.
3. **Send it to the remote agent.** Send `dbops_action_agent` this message, with the complete
   SQL and the root cause:

   ```text
   Request approval for this fix. Root cause: <one sentence>.
   <the complete CREATE OR ALTER PROCEDURE statement>
   ```

   It returns at once with a request ID (`REQ-...`) and status "pending".
4. **Ask for approval and stop.** Reply with the request ID, the target procedure, the
   one-line change, the SQL and the risk, then ask the operator for one of:
   - an approval ID: generate one on the SRE dashboard and reply `approve <REQ-...> <APR-...>`
   - or click **Approve** in the email, then reply `Request <REQ-...> is approved`

   Do not wait in the same turn.
5. **Run it.**
   - If the operator sent an approval ID, send `dbops_action_agent`:
     `Approve request <REQ-...> with approval ID <APR-...>, then run it.`
   - If they approved the email, send: `The approval for request <REQ-...> is done. Run it.`

   Report its result. Never make up, reuse or guess an approval ID.
6. **Verify.** Re-check reads per call and CPU, and compare with the baseline. CPU
   datapoints lag a few minutes; say so instead of calling it fixed early.

## Rules

- One change per request. A retry, a different SQL or a rollback needs a new request.
- If the remote agent rejects the SQL, report the error and stop. Do not rephrase it to get
  past the check.
- If the remote agent says the request is pending, rejected or expired, report that and do
  not run anything.
- End with: the request ID, what ran, before and after numbers, and that the change is in
  the SRE dashboard's **Approval history**.
- Keep the before-and-after table narrow so it fits the chat window: three columns (Signal,
  Before, After), one short value per cell such as `~25,000 (01:40)` or `OK since 01:42 UTC`,
  and plain words in the Signal column (no code formatting, no long names). Put sources,
  time ranges and caveats in a sentence or bullet under the table, never inside a cell.
