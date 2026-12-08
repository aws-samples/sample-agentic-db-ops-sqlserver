"""AgentCore Runtime entrypoint for Agent Kai.

Each invocation starts a fresh conversation and evidence set, runs Kai on the
request, and returns the answer with the result of the citation check.
"""
from bedrock_agentcore.runtime import BedrockAgentCoreApp

import agent_kai

app = BedrockAgentCoreApp()


@app.entrypoint
def kai(payload):
    request = payload.get("prompt", "")
    agent_kai.EVIDENCE.clear()
    agent_kai.agent.messages.clear()
    reply, status = agent_kai.answer(request)
    return {"answer": reply, "citation_check": status}


if __name__ == "__main__":
    app.run()
