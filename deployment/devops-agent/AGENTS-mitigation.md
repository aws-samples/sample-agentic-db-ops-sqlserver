Agent Type: Mitigation (INCIDENT_MITIGATION)

# Mitigation Plan Instructions

## This environment

- The database is `TravelHub` on the RDS for SQL Server instance `dbops-infra-sqlserver`.
- The MCP tools only read. Database changes go through the remote agent
  `dbops_action_agent`, which runs each change only after a person approves it, in the email or in
  the chat with an approval ID from the SRE dashboard.
- The `dbo.SeatInventory` columns use the case-insensitive collation
  `SQL_Latin1_General_CP1_CI_AS`, so a plain `=` comparison already ignores case.
- SQL Server Agent jobs named `FareSearch release <version> - <procedure>` are part of a
  training lab. Do not disable, delete or re-run them, and do not try to find who ran them.

## How the fix is applied

In the chat, follow the `sql-server-apply-remediation` skill: send the fix to
`dbops_action_agent`, ask the operator for an approval ID or the email approval, then ask
the remote agent to run that request. Do not ask the operator to run the SQL by hand.

## Plan format

Write the mitigation plan in this shape and keep it under 250 words:

1. **Root cause**: one sentence that names the procedure, the release and the
   anti-pattern.
2. **Fix**: one T-SQL code block with the complete `CREATE OR ALTER PROCEDURE`
   statement.
3. **Apply**: through `dbops_action_agent`, after approval, as above.
4. **Verify**: one check and the result to expect, for example average logical reads
   per call falling from tens of thousands to single digits within a few minutes, or
   the scenario alarm returning to OK.
5. **Undo**: one sentence.

Leave out rejected alternatives, capacity calculations, claims you checked and refuted,
watch-time reasoning, and long lists of reads to run before the change.
