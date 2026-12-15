"""apply_procedure_fix: the one tool on the gateway that changes the database.

It is classified MUTATIVE on the Agent Space association, so AWS Ops Agent shows an
approval card in the chat and runs it only after the operator approves. The
sql-server-apply-remediation skill makes the agent post an APPROVAL REQUEST first.

The tool replaces one existing stored procedure (CREATE OR ALTER PROCEDURE), recompiles
it, records the change in the dbops-approval-requests table (shown in the SRE
dashboard's Approval history) and sends an SNS email for information only.
"""
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict

import boto3

from config.settings import AWS_REGION
from shared_utils import get_db_connection, send_notification

APPROVAL_TABLE = os.getenv("APPROVAL_TABLE", "dbops-approval-requests")
REQUESTED_BY = "AWS Ops Agent (approved in chat)"

_PROC = re.compile(r"^CREATE\s+OR\s+ALTER\s+PROC(?:EDURE)?\s+((?:\[?\w+\]?\.)?\[?\w+\]?)", re.I)
# Never allowed, not even inside a procedure body
_FORBIDDEN = [
    (kw, re.compile(r"(?<![A-Z0-9_@#$])" + kw.replace(" ", r"\s+") + r"(?![A-Z0-9_@#$])"))
    for kw in ["DROP", "TRUNCATE", "GRANT", "REVOKE", "DENY", "ALTER LOGIN", "CREATE LOGIN",
               "ALTER DATABASE", "XP_CMDSHELL", "SP_CONFIGURE", "SHUTDOWN", "RECONFIGURE",
               "OPENROWSET", "OPENDATASOURCE"]
]
_GO = re.compile(r"^\s*GO\s*;?\s*$", re.I | re.M)
_LOCK_TIMEOUT = re.compile(r"^\s*SET\s+LOCK_TIMEOUT\s+\d+\s*;?\s*", re.I)


def _normalize(sql: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    text = re.sub(r"--[^\n]*", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _audit(event: str, **fields) -> None:
    """One AUDIT line per step, for CloudWatch Logs Insights (filter @message like /AUDIT/)."""
    print("AUDIT " + json.dumps({"audit": event, "timestamp": datetime.now(timezone.utc).isoformat(), **fields},
                                default=str), flush=True)


def _table():
    try:
        return boto3.resource("dynamodb", region_name=AWS_REGION).Table(APPROVAL_TABLE)
    except Exception:
        return None


def _record(table, request_id: str, **fields) -> None:
    """Write to the approval table. The change still runs if the table is missing."""
    if table is None:
        return
    try:
        if "created_at" in fields:
            table.put_item(Item={"request_id": request_id, **fields})
        else:
            names = {f"#{k}": k for k in fields}
            values = {f":{k}": v for k, v in fields.items()}
            table.update_item(Key={"request_id": request_id},
                              UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                              ExpressionAttributeNames=names, ExpressionAttributeValues=values)
    except Exception as e:
        print(f"approval table write skipped: {e}", flush=True)


def apply_procedure_fix(sql_statement: str, reason: str, risk_level: str = "MEDIUM") -> Dict[str, Any]:
    """Replace one existing stored procedure with CREATE OR ALTER PROCEDURE, then recompile it.

    MUTATIVE: call it only after the operator approved this exact statement in the chat.
    """
    sql_statement = _LOCK_TIMEOUT.sub("", _GO.sub("", sql_statement or "")).strip()
    stmt = _normalize(sql_statement)
    for keyword, pattern in _FORBIDDEN:
        if pattern.search(stmt.upper()):
            _audit("sql_rejected", reason=f"{keyword} is never allowed", sql_statement=sql_statement)
            return {"status": "rejected", "error": f"{keyword} is never allowed. Nothing ran."}
    m = _PROC.match(stmt)
    if not m:
        _audit("sql_rejected", reason="not CREATE OR ALTER PROCEDURE", sql_statement=sql_statement)
        return {"status": "rejected", "error": "Only CREATE OR ALTER PROCEDURE of an existing procedure is allowed. Nothing ran."}
    target = m.group(1).replace("[", "").replace("]", "")
    risk_level = (risk_level or "MEDIUM").upper()

    conn = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT OBJECT_ID(%s, 'P')", (target,))
        if cur.fetchone()[0] is None:
            _audit("sql_rejected", reason=f"{target} does not exist", sql_statement=sql_statement)
            return {"status": "rejected", "error": f"{target} does not exist. Only existing procedures can be replaced. Nothing ran."}

        now = datetime.now(timezone.utc).isoformat()
        request_id = "REQ-" + uuid.uuid4().hex[:12].upper()
        table = _table()
        _record(table, request_id, created_at=now, decided_at=now, status="approved",
                action="apply_procedure_fix", risk_level=risk_level, description=reason,
                sql_statement=sql_statement, requested_by=REQUESTED_BY, approval_id="in chat")
        _audit("approved_in_chat", request_id=request_id, target=target, risk_level=risk_level,
               reason=reason, sql_statement=sql_statement)
        try:
            cur.execute(sql_statement)
            cur.execute("EXEC sp_recompile %s", (target,))
            conn.commit()
        except Exception as e:
            _record(table, request_id, executed_at=datetime.now(timezone.utc).isoformat(), result=f"error: {e}"[:500])
            _audit("sql_executed", request_id=request_id, result="error", error=str(e)[:500])
            return {"status": "error", "request_id": request_id, "error": str(e)}
    finally:
        conn.close()

    ran = datetime.now(timezone.utc).isoformat()
    _record(table, request_id, executed_at=ran, result="success")
    _audit("sql_executed", request_id=request_id, result="success", target=target, sql_statement=sql_statement)
    send_notification(
        f"Change applied: {target}",
        f"For information only. No action needed.\n\nRequest ID: {request_id}\nApproved: in the AWS Ops Agent chat\n"
        f"Ran at: {ran}\nRisk level: {risk_level}\n\nReason:\n{reason}\n\nSQL:\n{sql_statement}",
        "INFO", agent_name="AWS Ops Agent")
    return {"status": "success", "request_id": request_id, "target": target, "ran_at": ran,
            "message": f"{target} replaced and recompiled. Recorded in the SRE dashboard's Approval history; notification email sent."}
