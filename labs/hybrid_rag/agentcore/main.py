"""AgentCore Runtime entrypoint for Agent Kai.

Payload:
  prompt    the traveler's message
  new       true to start a new conversation (forget earlier messages and evidence)
  history   optional earlier turns [{"q": ..., "a": ...}], used only when this session has no
            messages yet (for example after the runtime session timed out)
  stream    true to stream each tool call as it happens, then the answer (server-sent events)

Without "stream", Kai returns {"answer", "citation_check", "steps", "revisions"} in one response.
Each runtime session ID is its own conversation: follow-up questions keep Kai's context.
"""
import queue
import threading

from bedrock_agentcore.runtime import BedrockAgentCoreApp

import agent_kai

app = BedrockAgentCoreApp()


def _request(payload):
    """The request for Kai, and what the traveler wrote (for the citation check)."""
    if payload.get("new"):
        agent_kai.reset()
    request = asked = str(payload.get("prompt", ""))
    history = [t for t in (payload.get("history") or [])[-4:] if isinstance(t, dict)]
    if history and not agent_kai.agent.messages:
        earlier = "\n".join(f"Traveler: {str(t.get('q', ''))[:1500]}\nKai: {str(t.get('a', ''))[:3000]}" for t in history)
        request = f"Earlier in this conversation:\n{earlier}\n\nThe traveler now says: {request}"
        asked = " ".join(str(t.get("q", "")) for t in history) + " " + asked
    return request, asked


def _answer(request, asked):
    reply, status = agent_kai.answer(request, asked)
    steps = [{k: v for k, v in s.items() if k != "t0"} for s in agent_kai.TRACE]
    return {"answer": reply, "citation_check": status, "steps": steps, "revisions": list(agent_kai.REVISIONS)}


def _stream(request, asked):
    events = queue.Queue()

    def run():
        agent_kai.ON_STEP = lambda step: events.put({"step": step})
        try:
            events.put(_answer(request, asked))
        except Exception as e:
            events.put({"error": f"{type(e).__name__}: {e}"})
        finally:
            agent_kai.ON_STEP = None

    threading.Thread(target=run, daemon=True).start()
    while True:
        event = events.get()
        yield event
        if "step" not in event:
            return


@app.entrypoint
def kai(payload):
    request, asked = _request(payload)
    return _stream(request, asked) if payload.get("stream") else _answer(request, asked)


if __name__ == "__main__":
    app.run()
