"""Agent Kai for the Atlas "Meet Your Travel Planner" chat.

The chat talks to the Agent Kai you deploy to Amazon Bedrock AgentCore Runtime in
Lab 3 (page 5.2). Nothing here needs editing: the backend finds the runtime by name.
Until Kai is deployed, the chat says how to deploy it.

Kai can take longer than CloudFront waits for one request, so each message runs as a
background job: POST /app/api/chat returns a job ID and the page polls
GET /app/api/chat/{job_id} until the answer is ready.
"""
import json
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import boto3

REGION = os.getenv("AWS_REGION", "us-west-2")
RUNTIME_NAME = os.getenv("KAI_RUNTIME_NAME", "agentKai")

_clients = {}


def _client(name):
    if name not in _clients:
        _clients[name] = boto3.client(name, region_name=REGION)
    return _clients[name]


_pool = ThreadPoolExecutor(max_workers=4)
_jobs = {}
_lock = threading.Lock()
_cache = {"arn": None, "checked": 0.0}

NOT_DEPLOYED = ("Agent Kai isn't deployed yet. Deploy it in **Lab 3, page 5.2 Agent Kai with the graph**, "
                "then ask me again here.")
GREETING = ("Hi, I'm **Agent Kai**, the Atlas Adventures travel planner. Tell me your whole trip in one "
            "message: where or what kind of place, when, who is travelling, where you fly from, and "
            "anything you need, such as a rental car. Every fact in my answer cites the record it came from.")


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
                if rt.get("agentRuntimeName", "").startswith(RUNTIME_NAME) and rt.get("status") == "READY":
                    _cache["arn"] = rt["agentRuntimeArn"]
                    return _cache["arn"]
            token = page.get("nextToken")
            if not token:
                return None
    except Exception:
        return None


def _ask_kai(arn, message):
    resp = _client("bedrock-agentcore").invoke_agent_runtime(
        agentRuntimeArn=arn,
        runtimeSessionId=f"atlas-chat-{uuid.uuid4()}",
        payload=json.dumps({"prompt": message}).encode(),
    )
    body = resp["response"].read().decode()
    try:
        data = json.loads(body)
        if isinstance(data, str):
            data = json.loads(data)
    except ValueError:
        return body.strip()
    answer = data.get("answer", "").strip()
    check = data.get("citation_check")
    return f"{answer}\n\n_Citation check: {check}_" if check else answer


def _run(job_id, arn, message):
    try:
        text = _ask_kai(arn, message)
        result = {"status": "done", "message": text, "type": "text"}
    except Exception as e:
        result = {"status": "done", "type": "text",
                  "message": f"Agent Kai could not answer this time ({type(e).__name__}). Please ask again."}
    with _lock:
        _jobs[job_id] = result


def chat(message):
    """Answer a chat message: the greeting at once, otherwise a background job for Kai."""
    if not message.strip() or message.strip().lower().startswith("hello! i want to plan a trip"):
        return {"message": GREETING if runtime_arn() else f"{GREETING}\n\n{NOT_DEPLOYED}", "type": "text",
                "suggestions": []}
    arn = runtime_arn()
    if not arn:
        return {"message": NOT_DEPLOYED, "type": "text", "suggestions": []}
    job_id = uuid.uuid4().hex
    with _lock:
        _jobs[job_id] = {"status": "pending"}
    _pool.submit(_run, job_id, arn, message)
    return {"type": "pending", "job_id": job_id, "message": "Kai is planning your trip..."}


def result(job_id):
    with _lock:
        return _jobs.get(job_id, {"status": "done", "type": "text", "message": "This answer has expired. Please ask again."})
