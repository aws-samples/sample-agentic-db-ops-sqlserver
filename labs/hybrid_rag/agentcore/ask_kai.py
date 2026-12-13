"""Ask the deployed Agent Kai (AgentCore Runtime "agent_kai") one question.

Prints the same report as agent_kai.py: the answer, the tool trace, the records Kai cited
and the citation check.

Usage:  python3 agentcore/ask_kai.py "Beach trip in Santorni for my family in July, ..."
        python3 agentcore/ask_kai.py --json "..."     # the raw response instead
"""
import getpass
import json
import re
import os
import sys
import time
import uuid

import boto3
from botocore.config import Config

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import kai_report  # noqa: E402

REGION = os.getenv("AWS_REGION", "us-west-2")
TRAVELER = "cli-" + re.sub(r"[^A-Za-z0-9-]", "-", getpass.getuser())[:56]
NAME = os.getenv("KAI_RUNTIME_NAME", "agent_kai")


def invoke(prompt):
    control = boto3.client("bedrock-agentcore-control", region_name=REGION)
    runtime = None
    for waited in range(0, 361, 15):
        runtime = next((r for r in control.list_agent_runtimes()["agentRuntimes"] if r["agentRuntimeName"] == NAME), None)
        if not runtime or runtime["status"] not in ("CREATING", "UPDATING"):
            break
        # A deploy is still rolling out the new version (a few minutes); ask once it is READY.
        print(f"  {NAME} is {runtime['status']} ({waited}s); waiting for READY...", file=sys.stderr)
        time.sleep(15)
    if not runtime or runtime["status"] != "READY":
        state = runtime["status"] if runtime else "not deployed"
        sys.exit(f"{NAME} is {state}. Run: bash /workshop/labs/hybrid_rag/agentcore/deploy_kai.sh")
    client = boto3.client("bedrock-agentcore", region_name=REGION, config=Config(read_timeout=300))
    response = client.invoke_agent_runtime(agentRuntimeArn=runtime["agentRuntimeArn"], qualifier="DEFAULT",
                                           runtimeSessionId=f"ask-kai-{uuid.uuid4()}",
                                           # Kai keeps each conversation under a traveler ID: from
                                           # Code Editor, that is cli- and your Linux user name
                                           payload=json.dumps({"prompt": prompt, "traveler": TRAVELER}))
    return json.loads(response["response"].read())


def main():
    args = sys.argv[1:]
    raw = "--json" in args
    prompt = " ".join(a for a in args if a != "--json").strip()
    if not prompt:
        sys.exit(__doc__)
    if sys.stderr.isatty():
        sys.stderr.write(f"  Asking {NAME}...\r")
    body = invoke(prompt)
    kai_report.clear_progress()
    if raw:
        print(json.dumps(body, indent=2))
        return
    kai_report.report(prompt, body.get("answer", ""), body.get("steps", []), body.get("citation_check"),
                      f"deployed runtime {NAME}", body.get("revisions", []))


if __name__ == "__main__":
    main()
