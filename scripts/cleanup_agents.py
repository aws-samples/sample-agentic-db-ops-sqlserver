#!/usr/bin/env python3
"""Delete leftover AgentCore resources created by deployment/agentcore/deploy.sh.

AgentCore CLI v1 names deployed resources "<project>_<target>_<name>" with the
project name "dbopsAgents". The preferred teardown is `agentcore remove all --yes`
followed by `agentcore deploy --yes` (see deployment/agentcore/cleanup.sh). This
script is the API fallback: it removes only runtimes and memories whose name
starts with the project prefix, so unrelated resources are never touched.
It is idempotent; with nothing to delete it exits 0.
"""
import os

import boto3

REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
PROJECT_PREFIX = os.environ.get("AGENTCORE_PROJECT_NAME", "dbopsAgents") + "_"


def _paginate(call, key, **kwargs):
    items, token = [], None
    while True:
        if token:
            kwargs["nextToken"] = token
        resp = call(maxResults=50, **kwargs)
        items.extend(resp.get(key, []))
        token = resp.get("nextToken")
        if not token:
            return items


def _memory_name(mem):
    # Memory id looks like "<name>-<suffix>"; the summary may also carry a name.
    return mem.get("name") or mem.get("id", "")


def main():
    client = boto3.client("bedrock-agentcore-control", region_name=REGION)
    not_found = client.exceptions.ResourceNotFoundException

    print(f"Region: {REGION}; matching resources named '{PROJECT_PREFIX}*'\n")

    runtimes = [
        r for r in _paginate(client.list_agent_runtimes, "agentRuntimes")
        if r["agentRuntimeName"].startswith(PROJECT_PREFIX)
    ]
    if not runtimes:
        print("No matching agent runtimes found.")
    for r in runtimes:
        name, rid = r["agentRuntimeName"], r["agentRuntimeId"]
        if r.get("status") == "DELETING":
            print(f"  {name} already deleting, skipping")
            continue
        try:
            print(f"  Deleting agent runtime {name} ({rid})...")
            client.delete_agent_runtime(agentRuntimeId=rid)
            print(f"  ✅ {name} deleted")
        except not_found:
            print(f"  {name} not found (already deleted)")
        except Exception as e:
            print(f"  ⚠  Error deleting {name}: {e}")

    print()
    memories = [
        m for m in _paginate(client.list_memories, "memories")
        if _memory_name(m).startswith(PROJECT_PREFIX)
    ]
    if not memories:
        print("No matching memories found.")
    for m in memories:
        mid = m["id"]
        if m.get("status") == "DELETING":
            print(f"  Memory {mid} already deleting, skipping")
            continue
        try:
            print(f"  Deleting memory {mid}...")
            client.delete_memory(memoryId=mid)
            print("  ✅ Memory deleted")
        except not_found:
            print(f"  Memory {mid} not found (already deleted)")
        except Exception as e:
            print(f"  ⚠  Error deleting memory {mid}: {e}")

    print()
    print("  ℹ  AgentCore VPC ENIs are shared resources and may persist in your VPC")
    print("     for up to 8 hours after agent deletion; they are removed automatically.")
    print("     If deleting the VPC/subnet via CloudFormation, retain the subnet and")
    print("     security group, then retry after the ENIs are released.")
    print("\n✅ Cleanup complete")


if __name__ == "__main__":
    main()
