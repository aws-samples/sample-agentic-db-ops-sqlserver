"""AgentCore Runtime entrypoint: serves the Action Agent over the A2A protocol.

AgentCore Runtime's A2A contract: JSON-RPC and the agent card at /.well-known/agent-card.json
on 0.0.0.0:9000, plus GET /ping. AgentCore sets AGENTCORE_RUNTIME_URL, the public invocation
URL, which the agent card must advertise so AWS Ops Agent can call it.
"""
import os

import uvicorn
from a2a.types import AgentSkill
from fastapi import FastAPI
from strands.multiagent.a2a import A2AServer

from agent import agent

SKILLS = [
    AgentSkill(
        id="apply_approved_sql_fix",
        name="Apply an approved SQL Server fix",
        description=(
            "Applies a fix that an investigation found in the TravelHub database on Amazon RDS for "
            "SQL Server: a corrected stored procedure (CREATE OR ALTER PROCEDURE), a new index, or a "
            "statistics update. Every change needs a person's approval first: send the complete SQL "
            "statement and the root cause, and the agent returns a request ID at once and emails it. "
            "The person approves in the email, or sends an approval ID (APR-...) from the SRE "
            "dashboard, which you pass on with the request ID. Then ask the agent to run the request."
        ),
        tags=["sql-server", "rds", "remediation", "approval"],
        examples=[
            "Apply this corrected procedure, which fixes the CONVERT_IMPLICIT scan: CREATE OR ALTER PROCEDURE dbo.usp_HoldSeat ...",
            "The approval for request REQ-1A2B3C4D is done. Run it.",
            "Approve request REQ-1A2B3C4D with approval ID APR-5E6F7A8B, then run it.",
        ],
    ),
    AgentSkill(
        id="check_database_maintenance",
        name="Check SQL Server maintenance state",
        description=(
            "Read-only checks in TravelHub: stale statistics, index fragmentation, and the state "
            "and history of the three scenario alarms."
        ),
        tags=["sql-server", "rds", "statistics", "fragmentation", "alarm"],
        examples=["Which TravelHub tables have stale statistics?", "Is dbops-seatmap-alarm still in ALARM?"],
    ),
]

runtime_url = os.environ.get("AGENTCORE_RUNTIME_URL")
server = A2AServer(agent=agent, host="0.0.0.0", port=9000, http_url=runtime_url,
                   serve_at_root=bool(runtime_url), skills=SKILLS)

app = FastAPI(title="dbops_action_agent")


@app.get("/ping")
def ping():
    return {"status": "Healthy"}


app.mount("/", server.to_fastapi_app())

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9000)
