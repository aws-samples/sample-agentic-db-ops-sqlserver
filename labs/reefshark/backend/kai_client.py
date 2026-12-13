"""Agent Kai for the Atlas "Meet Your Travel Planner" chat.

The chat talks to Agent Kai on Amazon Bedrock AgentCore Runtime (agent_kai), deployed when the
environment starts and refreshed in
Lab 3 (page 4.1 Agent Kai). Nothing here needs editing: the backend finds the runtime by name.
Until Kai is ready, the chat says how to deploy it.

Kai can take longer than CloudFront waits for one request, so each message runs as a
background job: POST /app/api/chat returns a job ID and the page polls
GET /app/api/chat/{job_id}. While Kai works, the job lists each tool call so far (Kai
streams them); when Kai is done, it holds the answer.

Each chat conversation has its own conversation ID, used as the AgentCore runtime session
ID, so follow-up questions keep Kai's context. "New conversation" starts a new ID.
"""
import json
import os
import re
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
_jobs = {}
_lock = threading.Lock()
_cache = {"arn": None, "checked": 0.0}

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
MAX_JOBS = 200


def _update(job_id, **fields):
    with _lock:
        _jobs[job_id] = {**_jobs.get(job_id, {}), **fields}


def _ask_kai(job_id, arn, conversation_id, payload):
    """Invoke Kai with streaming; record each tool call on the job as it arrives."""
    resp = _client("bedrock-agentcore").invoke_agent_runtime(
        agentRuntimeArn=arn,
        runtimeSessionId=f"atlas-kai-{conversation_id}",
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


def _run(job_id, arn, conversation_id, payload):
    try:
        answer, check, steps, final = _ask_kai(job_id, arn, conversation_id, payload)
        extra = {k: final[k] for k in EXTRA if final.get(k) is not None}
        _update(job_id, status="done", type="text", message=answer, citation_check=check, steps=steps, **extra)
    except Exception as e:
        _update(job_id, status="done", type="text",
                message=f"Agent Kai could not answer this time ({type(e).__name__}). Please ask again.")


def chat(message, conversation_id=None, history=None, new=False):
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
    payload = {"prompt": message[:4000], "new": bool(new), "history": turns}
    job_id = uuid.uuid4().hex
    with _lock:
        while len(_jobs) >= MAX_JOBS:  # drop the oldest answers
            _jobs.pop(next(iter(_jobs)))
        _jobs[job_id] = {"status": "pending", "steps": []}
    _pool.submit(_run, job_id, arn, conversation_id, payload)
    return {"type": "pending", "job_id": job_id, "conversation_id": conversation_id,
            "message": "Kai is planning your trip..."}


def result(job_id):
    with _lock:
        return _jobs.get(job_id, {"status": "done", "type": "text", "message": "This answer has expired. Please ask again."})
