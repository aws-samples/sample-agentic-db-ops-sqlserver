"""Pattern 4 in the Atlas chat: Kai's ranked packages for the traveler's saved trip request.

The same code as labs/hybrid_rag/ask_kai.py (build()): hybrid search, rerank, one Claude call per
package that fills one row per need from the records, and the claim check in code. It takes about
half a minute, longer than CloudFront waits for one request, so it runs as a background job:
POST /app/api/kai-packages returns a job ID and the page polls GET /app/api/kai-packages/{job_id}.

The request is the newest one saved by prepare_request.py (Phase 1). Jobs are kept in memory and
belong to the traveler who started them.
"""
import os
import sys
import threading
import time
import uuid

HYBRID_DIR = os.getenv("HYBRID_RAG_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hybrid_rag"))
if HYBRID_DIR not in sys.path:
    sys.path.insert(0, HYBRID_DIR)

_jobs, _lock = {}, threading.Lock()


def _run(job_id, request_id):
    try:
        import ask_kai
        out = ask_kai.build(request_id)
        update = {"status": "done", "result": out}
    except Exception as e:  # the page shows the reason; the script gives the full trace
        update = {"status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"}
    with _lock:
        _jobs[job_id].update(update, finished=time.time())


def start(traveler_id):
    try:
        import ask_kai
        request_id = ask_kai.latest_request()
    except Exception as e:
        return {"status": "error", "error": f"{type(e).__name__}: {str(e)[:300]}"}
    if not request_id:
        return {"status": "error", "error": "No saved trip request yet. Run prepare_request.py in Phase 1 first."}
    job_id = uuid.uuid4().hex
    with _lock:
        for k in [k for k, j in _jobs.items() if time.time() - j["started"] > 3600]:
            del _jobs[k]
        _jobs[job_id] = {"traveler": traveler_id, "status": "pending", "started": time.time(), "request_id": request_id}
    threading.Thread(target=_run, args=(job_id, request_id), daemon=True).start()
    return {"status": "pending", "job_id": job_id, "request_id": request_id}


def result(traveler_id, job_id):
    with _lock:
        j = _jobs.get(job_id)
        if not j or j["traveler"] != traveler_id:
            return {"status": "error", "error": "Unknown job"}
        return {k: v for k, v in j.items() if k != "traveler"}
