"""AgentCore Runtime entrypoint for Agent Kai built from kai_layers.py (Pattern 3).

deploy_kai.sh uses this file instead of main.py when KAI_LAYER is set. Kai runs at that layer;
KAI_LAYER_GRAPH=1 adds the travel graph and the flight-delay tool.

At Layer 4 each runtime session is one conversation in AgentCore Memory (KAI_MEMORY_ID, made by
create_kai_memory.py), kept under the traveler who is chatting: the actor is the payload's
traveler ID. The session ID comes from the Atlas site (derived from the traveler and the
conversation), so a follow-up finds the conversation even after the runtime session has timed
out and restarted. Without a traveler ID, Kai at Layer 4 does not answer (fails closed).
Only callers with permission to invoke this runtime (IAM) can send a traveler ID: the Atlas
backend, after Amazon Cognito sign-in, and ask_kai.py in Code Editor.

Payload:
  prompt    the traveler's message
  new       true to start a new conversation (the site also sends a new session ID)
  history   optional earlier turns [{"q": ..., "a": ...}], used only without AgentCore Memory,
            when this session has no messages yet
  stream    true to stream each tool call as it happens, then the answer (server-sent events)
  traveler  the traveler's ID (letters, digits and dashes): the AgentCore Memory actor

The answer is {"answer", "citation_check", "steps", "revisions", "claims", "plan", "blocked",
"layer"}. claims is a list of {"text", "sources", "grounding"}; plan is the trip plan (Layer 4);
blocked names what the input guardrail blocked, or is null.
"""
import os
import queue
import re
import threading

from bedrock_agentcore.runtime import BedrockAgentCoreApp

import kai_layers

LAYER = int(os.getenv("KAI_LAYER", "4"))
MEMORY_ID = os.getenv("KAI_MEMORY_ID", "") if LAYER >= 4 else ""
TRAVELER = re.compile(r"^[A-Za-z0-9-]{1,64}$")
kai = kai_layers.configure(LAYER, graph=os.getenv("KAI_LAYER_GRAPH") == "1")
app = BedrockAgentCoreApp()
HIDDEN_STEPS = ("submit_answer",)
SESSION = {"key": None}  # the (traveler, conversation) this runtime session has loaded from AgentCore Memory


def _traveler(payload):
    t = str(payload.get("traveler") or "")
    return t if TRAVELER.match(t) else None


def _conversation(payload, session_id):
    """Load this traveler's conversation from AgentCore Memory, once per runtime session."""
    if MEMORY_ID:
        traveler = _traveler(payload)
        if not traveler or not session_id:
            raise PermissionError("No traveler ID: Kai keeps each conversation under the traveler who is chatting")
        if (traveler, session_id) != SESSION["key"]:
            kai_layers.use_memory(traveler, session=session_id, memory_id=MEMORY_ID)
            SESSION["key"] = (traveler, session_id)
        elif payload.get("new"):
            kai_layers.reset()
    elif payload.get("new"):
        kai_layers.reset()


def _context(payload):
    """Earlier turns sent by the site, when there is no AgentCore Memory and Kai has forgotten them."""
    history = [t for t in (payload.get("history") or [])[-4:] if isinstance(t, dict)]
    if MEMORY_ID or not history or kai.agent.messages:
        return None
    return "\n".join(f"Traveler: {str(t.get('q', ''))[:1500]}\nKai: {str(t.get('a', ''))[:3000]}" for t in history)


def _answer(payload, session_id):
    _conversation(payload, session_id)
    kai.TRAVELER = _traveler(payload)  # stored with each answer in the audit table
    question = str(payload.get("prompt", ""))[:4000]
    r = kai_layers.ask(question, keep_memory=LAYER >= 4, context=_context(payload))
    steps = [{k: v for k, v in s.items() if k != "t0"} for s in kai.TRACE if s["tool"] not in HIDDEN_STEPS]
    return {"answer": r["reply"], "citation_check": r["status"], "steps": steps, "revisions": r["revisions"],
            "claims": r["claims"], "plan": r["plan"], "blocked": r["blocked"], "layer": LAYER}


def _stream(payload, session_id):
    events = queue.Queue()

    def on_step(step):
        if step.get("tool") not in HIDDEN_STEPS:
            events.put({"step": step})

    def run():
        kai.ON_STEP = on_step
        try:
            events.put(_answer(payload, session_id))
        except Exception as e:
            events.put({"error": f"{type(e).__name__}: {e}"})
        finally:
            kai.ON_STEP = None

    threading.Thread(target=run, daemon=True).start()
    while True:
        event = events.get()
        yield event
        if "step" not in event:
            return


@app.entrypoint
def kai_entry(payload, context):
    session_id = getattr(context, "session_id", None)
    return _stream(payload, session_id) if payload.get("stream") else _answer(payload, session_id)


if __name__ == "__main__":
    app.run()
