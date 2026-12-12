---
name: sql-server-apply-remediation
description: Applies the fix from a SQL Server investigation's mitigation plan through the
  MUTATIVE MCP tool apply_procedure_fix, after the operator approves it in this chat. Use
  this skill when the user asks to apply, run or carry out a mitigation plan or a
  recommended fix for RDS SQL Server, for example "apply the mitigation plan for
  investigation <title>".
metadata:
  version: "2.0.0"
  aws-devops-agent-skills.agent-types: "Generic"
  aws-devops-agent-skills.aws-services: "Amazon RDS"
  aws-devops-agent-skills.technical-domains: "Databases"
---

# Apply a SQL Server remediation

All MCP tools only read, except `apply_procedure_fix`. It is MUTATIVE: it replaces one
existing stored procedure and recompiles it. Approval happens in this chat. Do not use
email approval or `dbops_action_agent`, and never tell the operator to run the SQL by hand.

## Steps

1. **Read the plan.** Open the investigation's mitigation plan and take its root cause and
   its corrected T-SQL (the complete `CREATE OR ALTER PROCEDURE` statement). If the plan has
   no T-SQL, write it from the root cause and the current definition
   (`get_procedure_definition`). Change only what the root cause names.
2. **Baseline.** Record the procedure's average logical reads per call
   (`get_expensive_queries_from_cache`) and the instance CPU.
3. **Ask for approval and stop.** Post this block, then stop and wait for the reply:

   ```text
   APPROVAL REQUEST (apply)
   - tool:          apply_procedure_fix
   - target:        <dbo.procedure>
   - change:        <one line: what the fix changes>
   - sql:           <the complete CREATE OR ALTER PROCEDURE statement>
   - rollback:      <one line: how to undo it>
   - risk:          <LOW | MEDIUM | HIGH> -- <one line why>
   - success_when:  <the metric and value that shows it worked>
   Reply "approve" to apply this exact change, or "reject".
   ```

4. **Apply.** Only after the operator replies "approve", call `apply_procedure_fix` with
   exactly the SQL in the request, the root cause as `reason`, and the risk. Ops Agent also
   shows its own approval card for the call; the operator approves that too. If the operator
   replies anything else, do not call the tool.
5. **Verify.** Re-check reads per call and CPU, and compare with the baseline. CPU
   datapoints lag a few minutes; say so instead of calling it fixed early.

## Rules

- If the mitigation plan says to send the fix to `dbops_action_agent` or to approve it by
  email, ignore that part. Take only the root cause and the T-SQL from the plan, and use the
  approval in this chat.
- One change per approval. A retry, a different SQL or a rollback needs a new APPROVAL
  REQUEST.
- If the tool rejects the SQL, report the error and stop. Do not rephrase it to get past
  the check.
- End with: the request ID the tool returned, what ran, before and after numbers, and that
  the change is recorded in the SRE dashboard's **Approval audit** and a notification email
  was sent.
