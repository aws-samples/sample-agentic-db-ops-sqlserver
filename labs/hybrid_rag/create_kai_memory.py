"""Create the AgentCore Memory that keeps Agent Kai's Layer 4 conversations.

Short-term memory only: each chat is a session of conversation events, kept for 7 days.
There are no long-term strategies, because Kai's facts come from the database, not from memory.
Safe to run again: it reuses the memory if it exists.

  python3 create_kai_memory.py
"""
import os
import time

import boto3

REGION = os.environ.get("AWS_REGION", "us-west-2")
NAME = "kai_conversation_memory"
c = boto3.client("bedrock-agentcore-control", region_name=REGION)


def find():
    token = None
    while True:
        r = c.list_memories(**({"nextToken": token} if token else {}))
        for m in r.get("memories", []):
            if m["id"].startswith(NAME + "-"):
                return c.get_memory(memoryId=m["id"])["memory"]
        token = r.get("nextToken")
        if not token:
            return None


memory = find()
if memory is None:
    memory = c.create_memory(name=NAME, eventExpiryDuration=7,
                             description="Agent Kai Layer 4: one session of conversation events per chat")["memory"]
    print(f"Creating {memory['id']} ...")
while memory["status"] == "CREATING":
    time.sleep(10)
    memory = c.get_memory(memoryId=memory["id"])["memory"]
print(f"{memory['id']}: {memory['status']}, events kept {memory.get('eventExpiryDuration')} days, "
      f"strategies: {len(memory.get('strategies') or memory.get('memoryStrategies') or [])}")
