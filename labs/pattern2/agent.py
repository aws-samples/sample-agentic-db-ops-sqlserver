"""Action Agent on AgentCore Runtime, the remote agent AWS Ops Agent calls (Lab 2).

The workshop deploys this agent at boot as the AgentCore runtime "dbops_action_agent" and
registers it in the sql-server-dbops Agent Space as a remote agent (A2A, IAM SigV4).

Ops Agent investigates and writes the fix. When you ask it to apply the fix, it sends the SQL
here. Changing the database takes two calls, because Ops Agent closes a remote-agent call after
one minute without data and nobody approves an email that fast:

  1. request_sql_approval  checks the SQL, stores it with a new approval request and emails you
                           the approve and reject links. It returns at once: "approval pending".
     approve_request       approves it in the chat instead, with an approval ID from the SRE
                           dashboard, in case the email never arrives.
  2. execute_sql           runs the stored SQL of an approved request, exactly as approved.

execute_sql is written below but not in TOOLS: in Lab 1 you add it and push the change with
  bash /workshop/labs/pattern2/deploy_action_agent.sh
"""
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict

import boto3
from strands import Agent, tool

from action_hooks import AuditHook, AuditTable, OneActionHook, RequestContext
# The Lab 1 Action Agent: its model (with the guardrail when BEDROCK_GUARDRAIL_ID is set),
# database connection and read-only tools.
from actions_agent_interactive import (
    AWS_REGION,
    GUARDRAIL_ID,
    check_index_fragmentation,
    check_stale_statistics,
    classify_action_risk,
    get_alarm_history,
    get_alarm_status,
    get_db_connection,
    model,
)

APPROVAL_TIMEOUT_SECONDS = int(os.getenv("APPROVAL_TIMEOUT_SECONDS", "1800"))
# Who asked: requested_by, requested_identity (the runtime's AWS identity) and request_prompt on every row
REQUEST_CONTEXT = RequestContext("AWS Ops Agent via dbops_action_agent")

# ----------------------------------------------------------------------------------------------
# Which SQL may run
# ----------------------------------------------------------------------------------------------
# sql_guard reads the SQL the way SQL Server does: strings ('...', N'...'), quoted names ("..."
# and [...]) and comments (-- and /* */). Only comments are skipped, so a "--" or "/*" inside a
# string cannot hide a second statement or a forbidden word from the checks.
#
#   Allowed            CREATE OR ALTER PROCEDURE of an existing procedure
#                      CREATE INDEX, one statement
#                      UPDATE STATISTICS, one statement
#   Never allowed      DROP, TRUNCATE, GRANT, REVOKE, DENY, KILL, ALTER TABLE, ALTER DATABASE,
#                      logins, users and roles, EXECUTE AS, dynamic SQL (EXEC(...),
#                      sp_executesql), xp_cmdshell, sp_configure, RECONFIGURE, SHUTDOWN,
#                      OPENROWSET, OPENDATASOURCE, OPENQUERY: in code, strings and procedure bodies
#   Rejected outright  an unterminated string or comment, a nested /* */ comment, and a
#                      carriage return without a line feed (SQL Server ends a -- comment there)
#
# Why a lexer and not a regex that strips comments: in
#   CREATE INDEX ix ON dbo.SeatInventory (FareClass) WHERE Status = 'a--'; TRUNCATE TABLE ...
# a regex removes everything after the "--", closing quote and TRUNCATE included, so the check
# passes while SQL Server runs both statements. sql_guard reads 'a--' as one string, then finds
# TRUNCATE and the second statement.
#
# The same checks run twice: in request_sql_approval before anyone approves, and in execute_sql
# on the stored statement before it runs. The statement that runs is the one that was checked.
import sql_guard  # noqa: E402  (next to this file; deploy_action_agent.sh packages it)


# AWS Ops Agent writes SQL the way client tools do. clean_sql drops that batch syntax before
# the checks, and the cleaned statement is what gets stored, approved and run.
_GO = re.compile(r"^\s*GO\s*;?\s*$", re.I | re.M)
_LOCK_TIMEOUT = re.compile(r"^\s*SET\s+LOCK_TIMEOUT\s+\d+\s*;?\s*", re.I)


def clean_sql(sql: str) -> str:
    """The statement to run, as AWS Ops Agent often writes it: drop GO separator lines and a
    leading SET LOCK_TIMEOUT, which are client-tool batch syntax, not part of the change."""
    return _LOCK_TIMEOUT.sub("", _GO.sub("", sql)).strip()


def check_sql(sql: str) -> Dict[str, Any]:
    """{'ok': True, 'kind', 'target'} for allowed SQL, else {'ok': False, 'error'}.

    kind is procedure, index or statistics. For a procedure it also checks that the procedure
    already exists: the agent may replace a FareSearch procedure, never add a new one.
    """
    check = sql_guard.check(sql)
    if not check["ok"] or check["kind"] != "procedure":
        return check
    # A procedure body may contain DML: creating the procedure does not run it.
    target = check["target"]
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute("SELECT OBJECT_ID(%s, 'P')", (target,))
        exists = cur.fetchone()[0] is not None
        conn.close()
    except Exception as e:
        return {"ok": False, "error": f"Could not check the procedure: {e}"}
    if not exists:
        return {"ok": False, "error": f"{target} does not exist. Only existing procedures can be replaced."}
    return check


def _audit(event: str, **fields) -> None:
    """One AUDIT line per step, for CloudWatch Logs Insights (filter @message like /AUDIT/)."""
    print("AUDIT " + json.dumps({"audit": event, "timestamp": datetime.now(timezone.utc).isoformat(), **fields},
                                default=str), flush=True)


def _approvals():
    api_url = os.getenv("APPROVAL_API_URL", "")
    table_name = os.getenv("APPROVAL_TABLE_NAME", "")
    topic_arn = os.getenv("APPROVAL_SNS_TOPIC_ARN", "")
    if not (api_url and table_name and topic_arn):
        return None
    table = boto3.resource("dynamodb", region_name=AWS_REGION).Table(table_name)
    return api_url, table, topic_arn


# ----------------------------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------------------------
@tool
def request_sql_approval(sql_statement: str, reason: str) -> Dict[str, Any]:
    """Ask a person to approve one SQL change before it runs. Use this for every change.

    Checks the statement, stores it with a new approval request and emails the approve and
    reject links. Returns at once with the request ID and status "pending". Tell the user to
    approve the email, then call execute_sql with the request ID when they say they approved it.

    Args:
        sql_statement: One CREATE OR ALTER PROCEDURE (of an existing procedure), CREATE INDEX or
            UPDATE STATISTICS statement, complete and ready to run
        reason: The root cause this change fixes, for the approver and the audit trail
    """
    sql_statement = clean_sql(sql_statement)
    check = check_sql(sql_statement)
    if not check["ok"]:
        _audit("sql_rejected", stage="request", reason=check["error"], sql_statement=sql_statement)
        return {"status": "rejected", "error": check["error"]}
    config = _approvals()
    if not config:
        return {"status": "error", "error": "The approval workflow is not set up yet (Lab 1, Autonomous remediation, Setup Guardrails)."}
    api_url, table, topic_arn = config
    request_id, token = "REQ-" + uuid.uuid4().hex[:12].upper(), str(uuid.uuid4())[:16]
    risk = "LOW" if check["kind"] == "statistics" else "MEDIUM"
    table.put_item(Item={
        "request_id": request_id, "status": "pending", "action": f"execute_sql ({check['kind']})",
        "risk_level": risk, "description": reason, "sql_statement": sql_statement, "token": token,
        **REQUEST_CONTEXT.fields(),
        "created_at": datetime.now(timezone.utc).isoformat(), "expires_at": int(time.time()) + APPROVAL_TIMEOUT_SECONDS,
    })
    # The email is a notification with approve and reject links. If it never arrives, the
    # operator can approve in the chat with an approval ID instead (approve_request).
    email_sent = True
    try:
        boto3.client("sns", region_name=AWS_REGION).publish(
            TopicArn=topic_arn,
            Subject=f"[{risk}] Approve: {check['kind']} change on {check['target']}"[:100],
            Message=(
                "Database change requested by AWS Ops Agent through the Action Agent\n\n"
                f"Request ID:  {request_id}\nRisk level:  {risk}\nTarget:      {check['target']}\n\n"
                f"Reason:\n{reason}\n\nSQL:\n{sql_statement}\n\n"
                f"APPROVE this change:\n{api_url}/approve?id={request_id}&token={token}\n\n"
                f"REJECT this change:\n{api_url}/reject?id={request_id}&token={token}\n\n"
                "Or approve it in the chat: generate an approval ID on the SRE dashboard and reply\n"
                f"approve {request_id} <approval ID>\n\n"
                f"The request expires in {APPROVAL_TIMEOUT_SECONDS // 60} minutes."
            ),
        )
    except Exception as e:
        email_sent = False
        _audit("email_failed", request_id=request_id, error=str(e)[:300])
    _audit("approval_requested", request_id=request_id, kind=check["kind"], target=check["target"],
           risk_level=risk, reason=reason, sql_statement=sql_statement)
    return {"status": "pending", "request_id": request_id, "risk_level": risk, "target": check["target"],
            "email_sent": email_sent,
            "message": (f"Approve request {request_id} in one of two ways: click Approve in the email, or "
                        f"generate an approval ID on the SRE dashboard and reply 'approve {request_id} <approval ID>'.")}


@tool
def approve_request(request_id: str, approval_id: str) -> Dict[str, Any]:
    """Approve a pending request in the chat, with an approval ID the operator generated on the
    SRE dashboard (APR-...). Use it only when the operator sends that approval ID. It does the
    same checks as the email approval page: the ID must exist, be unused and not expired, and
    it is used up by this approval.

    Args:
        request_id: The ID request_sql_approval returned (REQ-...)
        approval_id: The approval ID the operator sent (APR-...)
    """
    config = _approvals()
    if not config:
        return {"status": "error", "error": "The approval workflow is not set up yet."}
    _, table, _ = config
    approval_id = (approval_id or "").strip().upper()
    now = int(time.time())

    def refuse(why):
        _audit("approval_refused", request_id=request_id, approval_id=approval_id, reason=why, via="chat")
        return {"status": "refused", "error": f"{why} Nothing was approved."}

    if not approval_id.startswith("APR-"):
        return refuse("That is not an approval ID.")
    rec = table.get_item(Key={"request_id": approval_id}).get("Item")
    if not rec or rec.get("kind") != "approval_id":
        return refuse("That approval ID does not exist.")
    if rec.get("status") != "unused":
        return refuse("That approval ID was already used.")
    if int(rec.get("expires_at", 0)) <= now:
        return refuse("That approval ID has expired.")
    # Use it up first, so the same approval ID can never approve two requests
    try:
        table.update_item(Key={"request_id": approval_id},
                          UpdateExpression="SET #s = :used, used_for = :r, used_at = :t",
                          ConditionExpression="#s = :unused", ExpressionAttributeNames={"#s": "status"},
                          ExpressionAttributeValues={":used": "used", ":unused": "unused", ":r": request_id,
                                                     ":t": datetime.now(timezone.utc).isoformat()})
    except Exception:
        return refuse("That approval ID was already used.")
    decided_at = datetime.now(timezone.utc).isoformat()
    try:
        table.update_item(
            Key={"request_id": request_id},
            UpdateExpression="SET #s = :approved, decided_at = :ts, approval_id = :aid, approved_via = :via",
            ConditionExpression="attribute_exists(request_id) AND #s = :pending AND (attribute_not_exists(expires_at) OR expires_at > :now)",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":approved": "approved", ":ts": decided_at, ":aid": approval_id,
                                       ":via": "chat", ":pending": "pending", ":now": now})
    except Exception:
        # Give the approval ID back
        table.update_item(Key={"request_id": approval_id}, UpdateExpression="SET #s = :unused REMOVE used_for, used_at",
                          ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":unused": "unused"})
        req = table.get_item(Key={"request_id": request_id}).get("Item") or {}
        if not req:
            return refuse(f"There is no request {request_id}.")
        return refuse(f"Request {request_id} is {req.get('status')}, or it expired.")
    _audit("approval_decision", request_id=request_id, decision="approved", decided_at=decided_at,
           approval_id=approval_id, via="chat")
    return {"status": "approved", "request_id": request_id, "approval_id": approval_id, "decided_at": decided_at,
            "message": f"Request {request_id} is approved. Run it with execute_sql."}


@tool
def execute_sql(request_id: str) -> Dict[str, Any]:
    """Run the SQL of an approved request. It runs exactly the statement that was approved.

    Args:
        request_id: The ID request_sql_approval returned
    """
    config = _approvals()
    if not config:
        return {"status": "error", "error": "The approval workflow is not set up yet."}
    _, table, _ = config
    item = table.get_item(Key={"request_id": request_id}).get("Item")
    if not item:
        return {"status": "error", "error": f"No approval request {request_id}."}
    if item.get("status") != "approved":
        _audit("execute_refused", request_id=request_id, reason=f"status {item.get('status')}")
        return {"status": item.get("status", "pending"), "error": f"Request {request_id} is {item.get('status')}, not approved. Nothing ran."}
    if item.get("executed_at"):
        _audit("execute_refused", request_id=request_id, reason="already ran")
        return {"status": "error", "error": f"Request {request_id} already ran at {item['executed_at']}."}
    sql_statement = item["sql_statement"]
    check = check_sql(sql_statement)
    if not check["ok"]:
        return {"status": "rejected", "error": check["error"]}
    # Mark it first, so the same approval can never run twice
    table.update_item(Key={"request_id": request_id}, UpdateExpression="SET executed_at = :t",
                      ConditionExpression="attribute_not_exists(executed_at)",
                      ExpressionAttributeValues={":t": datetime.now(timezone.utc).isoformat()})
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql_statement)
        if check["kind"] == "procedure":
            cur.execute("EXEC sp_recompile %s", (check["target"],))
        conn.commit()
    except Exception as e:
        try:
            conn.rollback()  # the change runs in one transaction: a failure leaves the procedure as it was
        except Exception:
            pass
        table.update_item(Key={"request_id": request_id}, UpdateExpression="SET #r = :r",
                          ExpressionAttributeNames={"#r": "result"}, ExpressionAttributeValues={":r": f"error: {e}"[:500]})
        _audit("sql_executed", request_id=request_id, result="error", error=str(e)[:500],
               approval_id=item.get("approval_id", ""), approved_at=item.get("decided_at", ""), sql_statement=sql_statement)
        return {"status": "error", "request_id": request_id, "error": str(e)}
    finally:
        conn.close()
    table.update_item(Key={"request_id": request_id}, UpdateExpression="SET #r = :r",
                      ExpressionAttributeNames={"#r": "result"}, ExpressionAttributeValues={":r": "success"})
    _audit("sql_executed", request_id=request_id, result="success", kind=check["kind"], target=check["target"],
           approval_id=item.get("approval_id", ""), approved_at=item.get("decided_at", ""), sql_statement=sql_statement)
    return {"status": "success", "request_id": request_id, "kind": check["kind"], "target": check["target"],
            "approved_at": item.get("decided_at", ""), "approval_id": item.get("approval_id", ""), "message": f"{check['target']} changed as approved."}


SYSTEM_PROMPT = """You are the Action Agent for Amazon RDS for SQL Server (database TravelHub).
AWS Ops Agent sends you fixes it found during an investigation. You change the database only
through an approval:
1. For each change, call request_sql_approval with the complete SQL statement and the root cause.
   Reply with the request ID and tell the user to approve it: click Approve in the email, or
   send an approval ID (APR-...) from the SRE dashboard. The email is also a notification; if
   it does not arrive, the approval ID works. Do not wait for it.
2. When the user sends an approval ID for a request, call approve_request with both IDs. Never
   make up or reuse an approval ID; use only the one the user sent.
3. When the request is approved (by approve_request or the email), call execute_sql with its
   request ID and report the result. If execute_sql is not one of your tools, say that this
   agent cannot run changes yet.
Never rewrite a statement after it was sent for approval. For questions, use your read-only tools.
Answer briefly."""

# Lab 1: add execute_sql to the end of this list, then run deploy_action_agent.sh
TOOLS = [classify_action_risk, check_stale_statistics, check_index_fragmentation, get_alarm_status,
         get_alarm_history, request_sql_approval, approve_request]

# Enforced in code: one database change per request, and an AUDIT line per change. Approval is
# already enforced by execute_sql itself (it runs only the stored SQL of an approved request).
WRITE_TOOLS = {"execute_sql"}
# execute_sql records executed_at and result on its own request row; the hook adds a row for a
# call the one-change limit blocked, and for a request the Bedrock guardrail blocked.
HOOKS = [REQUEST_CONTEXT, OneActionHook(WRITE_TOOLS),
         AuditHook(WRITE_TOOLS, sink=lambda record: _audit("tool_call", **record), print_line=False,
                   table=AuditTable(), context=REQUEST_CONTEXT, risk_of=lambda name: "MEDIUM",
                   record_results=False, guardrail_id=GUARDRAIL_ID)]

agent = Agent(
    name="dbops_action_agent",
    description=("Applies approved fixes to the TravelHub database on Amazon RDS for SQL Server: a corrected "
                 "stored procedure, a new index or a statistics update, each only after a person approves it, by email or in the chat with an approval ID."),
    model=model, system_prompt=SYSTEM_PROMPT, tools=TOOLS, callback_handler=None, hooks=HOOKS,
)


if __name__ == "__main__":
    import sys
    print(agent(" ".join(sys.argv[1:]) or "Who are you and what tools do you have?"))
