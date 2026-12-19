"""Pattern 4 in the Atlas chat: Kai's ranked packages for the traveler's saved trip request.

The same code as labs/pattern4/ask_kai.py (build()): hybrid search, rerank, one Claude call per
package that fills one row per need from the records, and the claim check in code. It takes about
half a minute, longer than CloudFront waits for one request, so it runs as a background job:
POST /app/api/kai-packages returns a job ID and the page polls GET /app/api/kai-packages/{job_id}.

The request is the newest one saved by prepare_request.py (Phase 1), or the one the traveler just
agreed with Kai in the chat (kai_intent.py calls start_request()). Jobs are kept in SQLite
(job_store.py) for an hour and belong to the traveler who started them.
"""
import json
import os
import sys
import threading
import time
import uuid

# Lab 2 code: Pattern 4 (search), Pattern 3 (Kai) and the files they share.
LAB2_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
HYBRID_DIR = os.getenv("HYBRID_RAG_DIR", os.path.join(LAB2_DIR, "pattern4"))
for _d in (os.path.join(LAB2_DIR, "shared"), os.path.join(LAB2_DIR, "pattern3"), HYBRID_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import job_store  # noqa: E402

KIND = "packages"


def _run(job_id, request_id):
    try:
        import ask_kai
        out = ask_kai.build(request_id)
        update = {"status": "done", "result": out}
    except Exception as e:  # the page shows the reason; the script gives the full trace
        update = {"status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"}
    job_store.update(job_id, **update, finished=time.time())


def _has_traveler_column(kai_sql):
    return kai_sql("SELECT COL_LENGTH('dbo.SearchRequests', 'traveler_id') AS n")[0]["n"] is not None


def start(traveler_id, request_id=None):
    """Packages for one saved request (Search history): the traveler's own or a lab request (traveler_id NULL).
    Without a request ID, the newest saved request, as before."""
    try:
        from common import kai_sql
        if request_id is None:
            import ask_kai
            request_id = ask_kai.latest_request()
            if not request_id:
                return {"status": "error", "error": "No saved trip request yet. Tell Kai about your trip first, or run prepare_request.py in Phase 1."}
        else:
            who = "traveler_id" if _has_traveler_column(kai_sql) else "CAST(NULL AS NVARCHAR(128))"
            rows = kai_sql(f"SELECT {who} AS t FROM dbo.SearchRequests WHERE request_id = %s", (request_id,))
            if not rows or rows[0]["t"] not in (None, traveler_id):  # another traveler's trip
                return {"status": "error", "error": "No such saved trip."}
    except Exception as e:
        return {"status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"}
    return start_request(traveler_id, request_id)


def _trip(row):
    try:
        req = json.loads(row["r"])
    except (TypeError, ValueError):
        req = {}
    c = req.get("contract") if isinstance(req.get("contract"), dict) else {}
    return {"request_id": row["request_id"], "created_at": str(row["created_at"])[:16],
            "contract": {k: str(c.get(k) or "") for k in ("where", "when", "who", "must", "want")},
            "request": str(req.get("original") or "")[:500]}


def saved_trips(traveler_id, limit=20):
    """Search history: the traveler's saved requests, and the lab's (from prepare_request.py), newest first.
    Read as Kai's login."""
    from common import kai_sql
    cols = "request_id, created_at, CAST(request AS NVARCHAR(MAX)) AS r"
    if kai_sql("SELECT OBJECT_ID('dbo.SearchRequests') AS o")[0]["o"] is None:  # no requests saved yet
        return {"mine": [], "lab": []}
    if not _has_traveler_column(kai_sql):  # before sql/seed_bob_trip.sql adds the column: every request is a lab request
        return {"mine": [], "lab": [_trip(r) for r in kai_sql(f"SELECT TOP (%s) {cols} FROM dbo.SearchRequests ORDER BY request_id DESC", (limit,))]}
    mine = kai_sql(f"SELECT TOP (%s) {cols} FROM dbo.SearchRequests WHERE traveler_id = %s ORDER BY request_id DESC", (limit, traveler_id))
    lab = kai_sql(f"SELECT TOP (%s) {cols} FROM dbo.SearchRequests WHERE traveler_id IS NULL ORDER BY request_id DESC", (limit,))
    return {"mine": [_trip(r) for r in mine], "lab": [_trip(r) for r in lab]}


def start_request(traveler_id, request_id):
    """Packages for one saved request, e.g. the one the traveler just agreed in the chat (kai_intent.py)."""
    job_id = uuid.uuid4().hex
    job_store.put(job_id, traveler_id, KIND, {"status": "pending", "started": time.time(), "request_id": request_id})
    threading.Thread(target=_run, args=(job_id, request_id), daemon=True).start()
    return {"status": "pending", "job_id": job_id, "request_id": request_id}


def result(traveler_id, job_id):
    return job_store.get(job_id, traveler_id, KIND) or {"status": "error", "error": "This job has expired or is not yours. Please ask again."}
