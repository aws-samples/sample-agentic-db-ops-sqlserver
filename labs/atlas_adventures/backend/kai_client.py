"""Agent Kai for the Atlas "Meet Your Travel Planner" chat.

The chat talks to Agent Kai on Amazon Bedrock AgentCore Runtime (agent_kai), deployed when the
environment starts and refreshed in
Lab 3 (page 4.1 Agent Kai). Nothing here needs editing: the backend finds the runtime by name.
Until Kai is ready, the chat says how to deploy it.

Kai can take longer than CloudFront waits for one request, so each message runs as a
background job: POST /app/api/chat returns a job ID and the page polls
GET /app/api/chat/{job_id}. While Kai works, the job lists each tool call so far (Kai
streams them); when Kai is done, it holds the answer.

Each chat belongs to a signed-in traveler (traveler_auth.py). Kai keeps each traveler's
conversations in AgentCore Memory under that traveler's ID, and the runtime session ID is
derived from the traveler and the conversation, so one traveler cannot load another's.
"New conversation" starts a new conversation ID.

Jobs are kept in SQLite (KAI_JOBS_DB), so a restart of the app keeps finished answers. A job
that was still running when the app stopped is marked interrupted, and the page says so.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
RUNTIME_NAME = os.getenv("KAI_RUNTIME_NAME", "agent_kai")

_clients = {}


def _client(name):
    if name not in _clients:
        _clients[name] = boto3.client(name, region_name=REGION)
    return _clients[name]


_pool = ThreadPoolExecutor(max_workers=4)
_lock = threading.Lock()
_cache = {"arn": None, "checked": 0.0}

# ---- the job store: one SQLite file, so answers survive an app restart
JOBS_DB = os.getenv("KAI_JOBS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kai_jobs.sqlite"))
JOB_DAYS = 2  # answers older than this are removed


def _db():
    conn = sqlite3.connect(JOBS_DB, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _init_jobs():
    with _lock, _db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, traveler_id TEXT NOT NULL,
                     created REAL NOT NULL, data TEXT NOT NULL)""")
        c.execute("CREATE INDEX IF NOT EXISTS jobs_traveler ON jobs (traveler_id)")
        c.execute("DELETE FROM jobs WHERE created < ?", (time.time() - JOB_DAYS * 86400,))
        # Jobs that were running when the app stopped will not finish: say so instead of waiting
        for job_id, data in c.execute("SELECT job_id, data FROM jobs").fetchall():
            d = json.loads(data)
            if d.get("status") == "pending":
                d.update(status="done", type="text", interrupted=True,
                         message="Kai was interrupted when the app restarted. Please ask again.")
                c.execute("UPDATE jobs SET data = ? WHERE job_id = ?", (json.dumps(d), job_id))


_init_jobs()

NOT_DEPLOYED = ("Agent Kai isn't ready yet. Your environment deploys it as `agent_kai` when it starts. "
                "If Kai still doesn't answer, run `bash /workshop/labs/hybrid_rag/agentcore/deploy_kai.sh` "
                "in Code Editor (**Lab 3, page 4.1 Agent Kai**), then ask me again.")
GREETING = ("Hi, I'm **Agent Kai**, the Atlas Adventures travel planner. Tell me about your trip: where or "
            "what kind of place, when, who is travelling, where you fly from, and anything you need, such as "
            "a rental car. Then ask follow-ups, such as \"something cheaper for the stay?\", and I'll keep "
            "your trip plan up to date. Every fact I give cites the record it came from.")


def runtime_arn():
    """The ARN of the deployed Agent Kai runtime, or None. Cached for 60 seconds."""
    now = time.time()
    if _cache["arn"] or now - _cache["checked"] < 60:
        return _cache["arn"]
    _cache["checked"] = now
    try:
        token = None
        while True:
            page = _client("bedrock-agentcore-control").list_agent_runtimes(**({"nextToken": token} if token else {}))
            for rt in page.get("agentRuntimes", []):
                if rt.get("agentRuntimeName", "") == RUNTIME_NAME and rt.get("status") == "READY":
                    _cache["arn"] = rt["agentRuntimeArn"]
                    return _cache["arn"]
            token = page.get("nextToken")
            if not token:
                return None
    except Exception:
        return None


CONVERSATION_ID = re.compile(r"^[A-Za-z0-9-]{16,64}$")
SUGGESTIONS = [  # each one needs the travel graph (Lab 3, section 4)
    "Beach trip in Europe, maybe Santorni, for my family in July, flying from London. Kids love being in the water, and we need a rental car for our gear.",
    "I want a beach trip in Europe",  # open-ended: Kai has to ask, or pick from the data
]


def _update(job_id, **fields):
    with _lock, _db() as c:
        row = c.execute("SELECT data FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        data = {**(json.loads(row[0]) if row else {}), **fields}
        c.execute("UPDATE jobs SET data = ? WHERE job_id = ?", (json.dumps(data, default=str), job_id))


def session_id(traveler_id, conversation_id):
    """The AgentCore runtime (and memory) session for one traveler's conversation."""
    return "atlas-kai-" + hashlib.sha256(f"{traveler_id}:{conversation_id}".encode()).hexdigest()


def _ask_kai(job_id, arn, session, payload):
    """Invoke Kai with streaming; record each tool call on the job as it arrives."""
    resp = _client("bedrock-agentcore").invoke_agent_runtime(
        agentRuntimeArn=arn,
        runtimeSessionId=session,
        payload=json.dumps({**payload, "stream": True}).encode(),
    )
    steps, final = [], None
    if "text/event-stream" in resp.get("contentType", ""):
        # chunk_size=1: hand over each event as soon as it arrives (the default waits for 1 KB,
        # which holds back the first several steps)
        for line in resp["response"].iter_lines(chunk_size=1):
            line = line.decode() if isinstance(line, bytes) else line
            if not line.startswith("data: "):
                continue
            event = json.loads(line[6:])
            if isinstance(event, str):
                event = json.loads(event)
            if "step" in event:
                step = event["step"]
                i = next((n for n, s in enumerate(steps) if s.get("id") == step.get("id")), None)
                if i is None:
                    steps.append(step)
                else:
                    steps[i] = step
                _update(job_id, steps=list(steps))
            else:
                final = event
    else:  # a Kai deployed before streaming was added returns one JSON document
        final = json.loads(resp["response"].read().decode())
        if isinstance(final, str):
            final = json.loads(final)
    if not final or "error" in final:
        raise RuntimeError((final or {}).get("error", "no answer"))
    return final.get("answer", "").strip(), final.get("citation_check"), final.get("steps", steps), final


# What the page needs from a Kai that runs kai_layers.py (Pattern 3): the checked claims, the trip
# plan and what the guardrail blocked. A Kai without them sends only the answer text.
EXTRA = ("claims", "plan", "blocked", "layer", "revisions")


def _run(job_id, arn, session, payload):
    try:
        answer, check, steps, final = _ask_kai(job_id, arn, session, payload)
        extra = {k: final[k] for k in EXTRA if final.get(k) is not None}
        _update(job_id, status="done", type="text", message=answer, citation_check=check, steps=steps, **extra)
    except Exception as e:
        _update(job_id, status="done", type="text",
                message=f"Agent Kai could not answer this time ({type(e).__name__}). Please ask again.")


def chat(traveler_id, message, conversation_id=None, history=None, new=False):
    """Answer a chat message: the greeting at once, otherwise a background job for Kai."""
    if not message.strip() or message.strip().lower().startswith("hello! i want to plan a trip"):
        deployed = runtime_arn()
        return {"message": GREETING if deployed else f"{GREETING}\n\n{NOT_DEPLOYED}", "type": "text",
                "suggestions": SUGGESTIONS if deployed else []}
    arn = runtime_arn()
    if not arn:
        return {"message": NOT_DEPLOYED, "type": "text", "suggestions": []}
    if not conversation_id or not CONVERSATION_ID.match(conversation_id):
        conversation_id = uuid.uuid4().hex
    turns = [{"q": str(t.get("q", ""))[:1500], "a": str(t.get("a", ""))[:3000]}
             for t in (history or [])[-4:] if isinstance(t, dict)]
    # Kai keeps this traveler's conversation in AgentCore Memory under their traveler ID
    payload = {"prompt": message[:4000], "new": bool(new), "history": turns, "traveler": traveler_id}
    job_id = uuid.uuid4().hex
    with _lock, _db() as c:
        c.execute("INSERT INTO jobs (job_id, traveler_id, created, data) VALUES (?, ?, ?, ?)",
                  (job_id, traveler_id, time.time(), json.dumps({"status": "pending", "steps": []})))
    _pool.submit(_run, job_id, arn, session_id(traveler_id, conversation_id), payload)
    return {"type": "pending", "job_id": job_id, "conversation_id": conversation_id,
            "message": "Kai is planning your trip..."}


EXPIRED = {"status": "done", "type": "text", "message": "This answer has expired. Please ask again."}


def result(traveler_id, job_id):
    """A job's progress or answer, only for the traveler who asked."""
    with _lock, _db() as c:
        row = c.execute("SELECT data FROM jobs WHERE job_id = ? AND traveler_id = ?", (job_id, traveler_id)).fetchone()
    return json.loads(row[0]) if row else EXPIRED


# ---- Delete my data: the traveler's Kai memory, answer audit rows and saved jobs

def _memory_id():
    try:
        for m in _client("bedrock-agentcore-control").list_memories().get("memories", []):
            if m.get("id", "").startswith("kai_conversation_memory-") and m.get("status") == "ACTIVE":
                return m["id"]
    except Exception:
        pass
    return None


def delete_traveler_data(traveler_id):
    """Delete everything Atlas keeps about one traveler's chats. Returns what was deleted."""
    done = {"memory_events": 0, "memory_sessions": 0, "audit_rows": 0, "jobs": 0, "saved_trips": 0}
    mem = _memory_id()
    if mem:
        agc = _client("bedrock-agentcore")
        token = None
        while True:
            try:
                page = agc.list_sessions(memoryId=mem, actorId=traveler_id, **({"nextToken": token} if token else {}))
            except agc.exceptions.ResourceNotFoundException:
                break
            for sess in page.get("sessionSummaries", []):
                done["memory_sessions"] += 1
                etoken = None
                while True:
                    ev = agc.list_events(memoryId=mem, sessionId=sess["sessionId"], actorId=traveler_id,
                                         **({"nextToken": etoken} if etoken else {}))
                    for e in ev.get("events", []):
                        agc.delete_event(memoryId=mem, sessionId=sess["sessionId"], eventId=e["eventId"], actorId=traveler_id)
                        done["memory_events"] += 1
                    etoken = ev.get("nextToken")
                    if not etoken:
                        break
            token = page.get("nextToken")
            if not token:
                break
    import db
    rows, _ = db._run_db("IF COL_LENGTH('dbo.AgentAnswerAudit', 'TravelerID') IS NOT NULL "
                         "BEGIN DELETE FROM dbo.AgentAnswerAudit WHERE TravelerID = %s; SELECT @@ROWCOUNT AS n END",
                         (traveler_id,))
    done["audit_rows"] = int(rows[0]["n"]) if rows else 0
    # Saved Trips (TravelAI dbo.SearchRequests): Kai's login can only INSERT there, so this delete runs
    # as the app's admin login, like the audit rows above. The lab's own requests (traveler_id NULL) stay.
    rows, _ = db._run_db("IF COL_LENGTH('dbo.SearchRequests', 'traveler_id') IS NOT NULL "
                         "BEGIN DELETE FROM dbo.SearchRequests WHERE traveler_id = %s; SELECT @@ROWCOUNT AS n END",
                         (traveler_id,), dbname=os.getenv("TRAVELAI_DB", "TravelAI"))
    done["saved_trips"] = int(rows[0]["n"]) if rows else 0
    with _lock, _db() as c:
        done["jobs"] = c.execute("DELETE FROM jobs WHERE traveler_id = ?", (traveler_id,)).rowcount
    import job_store  # Pattern 4 jobs and drafts: the traveler's trip requests, answers and packages
    done["jobs"] += job_store.delete_traveler(traveler_id)
    return done
