"""Real agent activity for the SRE console: alerts + remediation trace.

Alerts are derived from the DynamoDB approval-requests table plus a live CPU
health line. The remediation trace is built from the latest approval request,
the current top query (procedure stats), and CPU before/after (from the 10-min
CloudWatch series).
"""
import os
import functools
from datetime import datetime, timezone

import boto3
import db

APPROVAL_TABLE = os.getenv("APPROVAL_TABLE", "dbops-approval-requests")


@functools.lru_cache(maxsize=1)
def _ddb():
    return boto3.client("dynamodb", region_name=db.REGION)


def _s(item, k, default=None):
    v = item.get(k)
    if not v:
        return default
    return v.get("S") or v.get("N") or default


def _hhmmss(iso):
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%H:%M:%S")
    except Exception:
        return str(iso)[11:19]


def approval_requests(limit=25):
    r = _ddb().scan(TableName=APPROVAL_TABLE)
    reqs = []
    for it in r.get("Items", []):
        if _s(it, "kind") == "approval_id":
            continue  # approval IDs generated on the dashboard, not requests
        reqs.append({
            "request_id": _s(it, "request_id"),
            "action": _s(it, "action"),
            "description": _s(it, "description"),
            "sql": _s(it, "sql_statement"),
            "risk": _s(it, "risk_level"),
            "status": _s(it, "status"),
            "created_at": _s(it, "created_at"),
            "decided_at": _s(it, "decided_at"),
            "requested_by": _s(it, "requested_by"),
            "executed_at": _s(it, "executed_at"),
            "approval_id": _s(it, "approval_id"),
            "result": _s(it, "result"),
            # SRE dashboard writes decided_via; the Action Agent's approve_request writes approved_via = "chat";
            # the email Lambda writes neither, so audit() labels a decided record with no channel as email.
            "decided_via": _s(it, "decided_via") or _s(it, "approved_via"),
        })
    reqs.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return reqs[:limit]


STATUS_MAP = {
    "pending": ("action", "Actions"), "approved": ("approval", "Supervisor"),
    "executed": ("success", "Actions"), "completed": ("success", "Actions"),
    "rejected": ("error", "Supervisor"), "denied": ("error", "Supervisor"),
}


def alerts():
    out = []
    try:
        series = db.live_cpu_series()
        cur = series[-1] if series else None
        if cur is None:
            series, cur = db.rds_cpu(10)
        if cur is not None:
            peak = max(series) if series else cur
            typ = "warning" if cur >= 80 else ("success" if cur < 50 else "info")
            out.append({"time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                        "type": typ, "agent": "Health",
                        "msg": "CPU " + str(cur) + "% (10-min peak " + str(peak) + "%)"})
    except Exception:
        pass
    try:
        for r in approval_requests(25):
            st = (r.get("status") or "").lower()
            typ, agent = STATUS_MAP.get(st, ("info", "Actions"))
            desc = r.get("description") or r.get("action") or "remediation"
            if len(desc) > 130:
                desc = desc[:130] + "..."
            out.append({"time": _hhmmss(r.get("decided_at") or r.get("created_at")),
                        "type": typ, "agent": agent, "msg": "[" + st + "] " + desc})
    except Exception as e:
        # The approval table is created in the Autonomous Remediation lab; until
        # then there are simply no approval events to show.
        if "ResourceNotFoundException" not in str(e):
            out.append({"time": "", "type": "error", "agent": "System",
                        "msg": "approval table unavailable: " + str(e)[:80]})
    return out


def _top_proc():
    sql = ("SELECT TOP 1 OBJECT_NAME(object_id) pn, "
           "total_worker_time/NULLIF(execution_count,0)/1000 avg_cpu_ms "
           "FROM sys.dm_exec_procedure_stats WHERE OBJECT_NAME(object_id) LIKE 'sp_%' "
           "ORDER BY total_worker_time DESC")
    rows, _ = db._run_db(sql, dbname=db.TRAVELHUB_DB)
    return rows[0] if rows else None


def remediation():
    reqs = approval_requests(25)
    latest = reqs[0] if reqs else None
    try:
        series, cur = db.rds_cpu(10)
    except Exception:
        series, cur = [], None
    peak = max(series) if series else cur
    steps = [{"step": "Think",
              "content": "CPU peaked at " + str(peak) + "% (now " + str(cur) + "%). Investigating top query consumers via procedure stats."}]
    try:
        tp = _top_proc()
        if tp:
            steps.append({"step": "Act",
                          "content": "Top consumer: " + str(tp["pn"]) + " at ~" + str(tp["avg_cpu_ms"]) + " ms/call CPU."})
    except Exception:
        pass
    if latest:
        steps.append({"step": "Observe", "content": latest.get("description") or "Analyzing execution plan."})
        steps.append({"step": "Evaluate",
                      "content": "Proposed " + str(latest.get("action")) + " (risk: " + str(latest.get("risk")) + "). Status: " + str(latest.get("status")) + "."})
        steps.append({"step": "Fix", "content": latest.get("sql") or "(no SQL statement)"})
    return {"steps": steps, "cpu_before": peak, "cpu_after": cur,
            "status": (latest or {}).get("status"), "request_id": (latest or {}).get("request_id")}


def audit(limit=50):
    """The approval audit trail: every change an agent asked for, who decided it, and whether it ran."""
    out = []
    for r in approval_requests(limit):
        out.append({
            "request_id": r.get("request_id"),
            "requested": _hhmmss(r.get("created_at")),
            "requested_by": r.get("requested_by") or "",
            "action": r.get("action") or "",
            "risk": r.get("risk") or "",
            "sql": r.get("sql") or "",
            "reason": r.get("description") or "",
            "decision": r.get("status") or "",
            "decided": _hhmmss(r.get("decided_at")),
            "approval_id": r.get("approval_id") or "",
            "ran": _hhmmss(r.get("executed_at")),
            "result": r.get("result") or "",
            "decided_via": r.get("decided_via") or ("email" if r.get("decided_at") and r.get("status") in ("approved", "rejected") else ""),
        })
    return out


def decide(request_id, decision):
    """Approve or reject a pending request from the SRE dashboard (Approval history).

    Same rules as the email approval page: the request must exist, still be pending and not
    have expired. The conditional update makes the decision one-time; the agent polling the
    record sees the new status and runs (or drops) the change.
    """
    import time
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if not (request_id or "").startswith("REQ-"):
        raise ValueError("unknown request")
    status = "approved" if decision == "approve" else "rejected"
    now = datetime.now(timezone.utc)
    try:
        _ddb().update_item(
            TableName=APPROVAL_TABLE, Key={"request_id": {"S": request_id}},
            UpdateExpression="SET #s = :status, decided_at = :ts, approval_id = :aid, decided_via = :via",
            ConditionExpression=("attribute_exists(request_id) AND #s = :pending "
                                 "AND (attribute_not_exists(expires_at) OR expires_at > :now)"),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":status": {"S": status}, ":ts": {"S": now.isoformat()}, ":pending": {"S": "pending"},
                ":aid": {"S": "SRE dashboard"}, ":via": {"S": "SRE dashboard"},
                ":now": {"N": str(int(time.time()))},
            })
    except _ddb().exceptions.ConditionalCheckFailedException:
        raise ValueError("This request is no longer pending, or it has expired.")
    print("AUDIT " + __import__("json").dumps({"audit": "approval_decided", "request_id": request_id,
                                                "decision": status, "decided_at": now.isoformat(),
                                                "decided_via": "SRE dashboard"}), flush=True)
    return {"request_id": request_id, "status": status, "decided_at": now.isoformat()}


APPROVAL_ID_MINUTES = 60


def generate_approval_id():
    """An approval ID for the approval page: APR- and 16 characters, unused, valid for 60 minutes."""
    import time, uuid
    aid = "APR-" + uuid.uuid4().hex[:16].upper()
    now = datetime.now(timezone.utc)
    _ddb().put_item(TableName=APPROVAL_TABLE, Item={
        "request_id": {"S": aid}, "kind": {"S": "approval_id"}, "status": {"S": "unused"},
        "created_at": {"S": now.isoformat()}, "generated_by": {"S": "SRE dashboard"},
        "expires_at": {"N": str(int(time.time()) + APPROVAL_ID_MINUTES * 60)},
    }, ConditionExpression="attribute_not_exists(request_id)")
    print("AUDIT " + __import__("json").dumps({"audit": "approval_id_generated", "approval_id": aid,
                                                "generated_at": now.isoformat(), "valid_minutes": APPROVAL_ID_MINUTES}), flush=True)
    return {"approval_id": aid, "valid_minutes": APPROVAL_ID_MINUTES}
