"""AgentCore Runtime entrypoint for Agent Kai built from kai_layers.py (Pattern 3).

deploy_kai.sh uses this file instead of main.py when KAI_LAYER is set. Kai runs at that layer;
KAI_LAYER_GRAPH=1 adds the travel graph and the flight-delay tool.

At Layer 4 each runtime session is one conversation in AgentCore Memory (KAI_MEMORY_ID, made by
create_kai_memory.py). The session ID is the Atlas site's conversation ID, so a follow-up finds
the conversation even after the runtime session has timed out and restarted.

Payload:
  prompt    the traveler's message
  new       true to start a new conversation (the site also sends a new session ID)
  history   optional earlier turns [{"q": ..., "a": ...}], used only without AgentCore Memory,
            when this session has no messages yet
  stream    true to stream each tool call as it happens, then the answer (server-sent events)

The answer is {"answer", "citation_check", "steps", "revisions", "claims", "plan", "blocked",
"layer"}. claims is a list of {"text", "sources", "grounding"}; plan is the trip plan (Layer 4);
blocked names what the input guardrail blocked, or is null.
"""
import os
import queue
import threading

from bedrock_agentcore.runtime import BedrockAgentCoreApp

import kai_layers

LAYER = int(os.getenv("KAI_LAYER", "4"))
MEMORY_ID = os.getenv("KAI_MEMORY_ID", "") if LAYER >= 4 else ""
ACTOR = "atlas-traveler"
kai = kai_layers.configure(LAYER, graph=os.getenv("KAI_LAYER_GRAPH") == "1")
app = BedrockAgentCoreApp()
HIDDEN_STEPS = ("submit_answer",)
SESSION = {"id": None}  # the conversation this runtime session has loaded from AgentCore Memory


def _conversation(payload, session_id):
    """Load this session's conversation from AgentCore Memory, once per runtime session."""
    if MEMORY_ID and session_id and session_id != SESSION["id"]:
        kai_layers.use_memory(ACTOR, session=session_id, memory_id=MEMORY_ID)
        SESSION["id"] = session_id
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
