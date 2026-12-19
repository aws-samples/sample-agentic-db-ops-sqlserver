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
    try:
        r = _ddb().scan(TableName=APPROVAL_TABLE)
    except _ddb().exceptions.ResourceNotFoundException:
        return []  # the table is created in Pattern 1 (Set up safety infrastructure)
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
            "requested_identity": _s(it, "requested_identity"),
            "request_prompt": _s(it, "request_prompt"),
            "decided_by": _s(it, "decided_by"),
            "executed_at": _s(it, "executed_at"),
            "approval_id": _s(it, "approval_id"),
            "result": _s(it, "result"),
            # SRE dashboard writes decided_via; the Action Agent's approve_request writes approved_via = "chat";
            # the email Lambda writes neither, so audit() labels a decided record with no channel as email.
            "decided_via": _s(it, "decided_via") or _s(it, "approved_via"),
        })
    reqs.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return reqs[:limit]


def approved_by(r):
    """Who or what decided a request, for Approval history: a person and the channel, the LOW
    risk policy, or the control that blocked it."""
    st = (r.get("status") or "").lower()
    if st == "auto_approved":
        return "auto (LOW)"
    if st == "blocked":
        return r.get("decided_via") or "blocked"
    if st in ("pending", "") or not r.get("decided_at"):
        return ""
    via = r.get("decided_via") or ("email" if st in ("approved", "rejected", "cancelled") else "")
    by = r.get("decided_by")
    return f"{by} via {via}" if by and via else (by or via)




ALARM_PREFIX = os.environ.get("ALARM_PREFIX", "dbops-")
_OPS = {"GreaterThanThreshold": ">", "GreaterThanOrEqualToThreshold": ">=",
        "LessThanThreshold": "<", "LessThanOrEqualToThreshold": "<="}


def _when(ts):
    """HH:MM:SS for today (UTC), MM-DD HH:MM for older events."""
    ts = ts.astimezone(timezone.utc)
    if ts.date() == datetime.now(timezone.utc).date():
        return ts.strftime("%H:%M:%S")
    return ts.strftime("%m-%d %H:%M")


def alerts():
    """Real-time alerts: the CloudWatch alarms for the workshop (dbops-*). Each state change in
    the last 24 hours, newest first; an alarm with no recent change shows its current state."""
    cw = db._cw()
    alarms = {a["AlarmName"]: a for a in
              cw.describe_alarms(AlarmNamePrefix=ALARM_PREFIX, AlarmTypes=["MetricAlarm"]).get("MetricAlarms", [])}

    def rule(a):
        return f'{a.get("MetricName", "metric")} {_OPS.get(a.get("ComparisonOperator"), "vs")} {a.get("Threshold", 0):g}'

    out, seen = [], set()
    hist = cw.describe_alarm_history(HistoryItemType="StateUpdate", AlarmTypes=["MetricAlarm"],
                                     StartDate=datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - 86400, timezone.utc),
                                     ScanBy="TimestampDescending", MaxRecords=100).get("AlarmHistoryItems", [])
    for h in hist:
        name = h.get("AlarmName", "")
        if name not in alarms:
            continue
        seen.add(name)
        to = h.get("HistorySummary", "").rsplit(" to ", 1)[-1].strip()
        firing = to == "ALARM"
        out.append({"time": _when(h["Timestamp"]), "type": "error" if firing else "success",
                    "agent": name,
                    "status": "Alarm fired" if firing else ("Alarm cleared" if to == "OK" else (to or "update")),
                    "msg": rule(alarms[name]) if firing else "back to normal"})
        if len(out) >= 20:
            break
    for name, a in alarms.items():
        if name in seen:
            continue
        st = a.get("StateValue", "")
        out.append({"time": _when(a["StateUpdatedTimestamp"]),
                    "type": "error" if st == "ALARM" else ("success" if st == "OK" else "info"),
                    "agent": name,
                    "status": "In alarm" if st == "ALARM" else ("No alarm" if st == "OK" else st),
                    "msg": rule(a) if st == "ALARM" else "watching " + rule(a)})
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
            "requested_identity": r.get("requested_identity") or "",
            "request_prompt": r.get("request_prompt") or "",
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
            "decided_by": r.get("decided_by") or "",
            "approved_by": approved_by(r),
        })
    return out


def decide(request_id, decision, operator):
    """Approve or reject a pending request from the SRE dashboard (Approval history).

    operator is the signed-in SRE (sre_auth.require_sre): its Cognito username is stored as
    decided_by and its sub as decided_by_sub.

    Same rules as the email approval page: the request must exist, still be pending and not
    have expired. The conditional update makes the decision one-time; the agent polling the
    record sees the new status and runs (or drops) the change.
    """
    import time
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if not (request_id or "").startswith("REQ-"):
        raise ValueError("unknown request")
    if not (operator or {}).get("username") or not operator.get("sub"):
        raise ValueError("Sign in to approve")
    status = "approved" if decision == "approve" else "rejected"
    now = datetime.now(timezone.utc)
    # Every decision gets its own approval ID, the same APR- form the email approval page uses.
    import uuid
    aid = "APR-" + uuid.uuid4().hex[:16].upper()
    try:
        _ddb().update_item(
            TableName=APPROVAL_TABLE, Key={"request_id": {"S": request_id}},
            UpdateExpression=("SET #s = :status, decided_at = :ts, approval_id = :aid, decided_via = :via, "
                              "decided_by = :by, decided_by_sub = :sub"),
            ConditionExpression=("attribute_exists(request_id) AND #s = :pending "
                                 "AND (attribute_not_exists(expires_at) OR expires_at > :now)"),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":status": {"S": status}, ":ts": {"S": now.isoformat()}, ":pending": {"S": "pending"},
                ":aid": {"S": aid}, ":via": {"S": "SRE dashboard"},
                ":by": {"S": operator["username"]}, ":sub": {"S": operator["sub"]},
                ":now": {"N": str(int(time.time()))},
            })
    except _ddb().exceptions.ConditionalCheckFailedException:
        raise ValueError("This request is no longer pending, or it has expired.")
    print("AUDIT " + __import__("json").dumps({"audit": "approval_decided", "request_id": request_id,
                                                "decision": status, "decided_at": now.isoformat(), "approval_id": aid,
                                                "decided_via": "SRE dashboard",
                                                "decided_by": operator["username"]}), flush=True)
    return {"request_id": request_id, "status": status, "decided_at": now.isoformat(), "approval_id": aid,
            "decided_by": operator["username"], "approved_by": f"{operator['username']} via SRE dashboard"}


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
