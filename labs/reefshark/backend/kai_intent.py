"""Pattern 4 intent mapping in the Atlas chat: agree the traveler's intent with Kai before any search runs.

The same steps as labs/hybrid_rag/prepare_request.py, one chat turn at a time:
1. POST /app/api/kai-intent {request}: Kai's questions (up to 3) and data warnings (up to 2).
2. POST /app/api/kai-intent/contract {intent_id, answers}: the contract (where, when, who, must, want).
   The request JSON Kai drafted stays here, under a draft ID, until the traveler agrees.
3. POST /app/api/kai-intent/confirm {draft_id}: check it, save it in dbo.SearchRequests, and start
   Kai's packages for that request (kai_packages.start_request). The page polls the package job.

Steps 1 and 2 call Claude, which takes a few seconds, so they run as background jobs like the
packages: the POST returns a job ID and the page polls GET /app/api/kai-intent/{job_id}.

Every query here runs as Kai's least-privilege login (common.kai_sql, dbops_kai_agent): it reads the
data profile, and its only write is INSERT on TravelAI dbo.SearchRequests (create_kai_login.py), with the
traveler's ID, so the request shows in their Search history.
Jobs and drafts are kept in SQLite (job_store.py) for an hour and belong to the traveler who started them.
"""
import threading
import time
import uuid

import job_store
import kai_packages  # puts labs/hybrid_rag on sys.path

MAX_REQUEST, MAX_ANSWER = 1000, 300
EXPIRED = "That trip request has expired. Please tell Kai about your trip again."


def _error(e):
    return {"status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"}


def _start(traveler_id, kind, work):
    job_id = uuid.uuid4().hex
    job_store.put(job_id, traveler_id, kind, {"kind": kind, "status": "pending", "started": time.time()})

    def run():
        try:
            update = {"status": "done", "result": work()}
        except Exception as e:  # the page shows the reason
            update = _error(e)
        job_store.update(job_id, **update, finished=time.time())

    threading.Thread(target=run, daemon=True).start()
    return {"status": "pending", "job_id": job_id}


def clarify(traveler_id, request):
    """Step 1: Kai reads the request and the data profile, and asks before it searches."""
    request = " ".join(request.split())[:MAX_REQUEST]
    if not request:
        return {"status": "error", "error": "Tell Kai about your trip first."}

    def work():
        import prepare_request
        from common import kai_sql
        out = prepare_request.clarify(request, run=kai_sql)
        return {"request": request, "questions": [str(q) for q in out["questions"]],
                "warnings": [str(w) for w in out["warnings"]], "options": out.get("options") or [],
                "topics": out.get("topics") or []}
    return _start(traveler_id, "clarify", work)


def contract(traveler_id, intent_id, answers, extra=None):
    """Step 2: the traveler's answers to the questions of one clarify job -> the contract.
    extra: what the traveler added with "Edit" > "Add something to my trip", added to the request."""
    j = job_store.get(intent_id, traveler_id, "clarify")
    if not j or j.get("status") != "done":
        return {"status": "error", "error": EXPIRED}
    pre = j["result"]
    qa = [{"question": q, "answer": (answers[i] if i < len(answers) else "").strip()[:MAX_ANSWER]}
          for i, q in enumerate(pre["questions"])]
    added = [" ".join(str(x).split())[:MAX_ANSWER] for x in (extra or [])[:3]]
    request = " ".join([pre["request"]] + [f"Also: {x.rstrip('.')}." for x in added if x])

    def work():
        import prepare_request
        from common import kai_sql
        d = prepare_request.draft(request, qa, pre["warnings"], run=kai_sql)
        fields = {k: str(v) for k, v in d["contract"].items()}
        draft_id = uuid.uuid4().hex
        job_store.put(draft_id, traveler_id, "draft", {"request": request, "qa": qa, "contract": fields,
                                                      "request_json": d["request_json"]})
        return {"draft_id": draft_id, "contract": fields}
    return _start(traveler_id, "contract", work)


def confirm(traveler_id, draft_id):
    """Step 3: "Search with this". Save the drafted request as Kai's login, then start Kai's packages for it."""
    d = job_store.take(draft_id, traveler_id, "draft")  # saved once, even if the button is clicked twice
    if not d:
        return {"status": "error", "error": "That contract has expired. Please tell Kai about your trip again."}
    try:
        import prepare_request
        from common import kai_sql
        try:
            saved = prepare_request.save(d["request_json"], d["request"], d["qa"], d["contract"], run=kai_sql,
                                         traveler_id=traveler_id)
        except Exception as e:
            if "traveler_id" not in str(e):
                raise
            # dbo.SearchRequests has no traveler_id column yet (run sql/seed_bob_trip.sql): save it as a lab request
            saved = prepare_request.save(d["request_json"], d["request"], d["qa"], d["contract"], run=kai_sql)
    except Exception as e:
        job_store.put(draft_id, traveler_id, "draft", d)  # nothing was saved, so the traveler can try again
        return _error(e)
    job = kai_packages.start_request(traveler_id, saved["request_id"])
    job["check"] = "passed" if not saved["errors"] else "failed: " + "; ".join(saved["errors"][:4])
    return job


def result(traveler_id, job_id):
    for kind in ("clarify", "contract"):
        j = job_store.get(job_id, traveler_id, kind)
        if j:
            return j
    return {"status": "error", "error": EXPIRED}
