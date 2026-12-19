"""Look inside Kai's AgentCore Memory, or clear your conversations (Lab 2, Pattern 3, Layer 4).

  python3 kai_memory.py            pick from a menu with the arrow keys
  python3 kai_memory.py --show     the memory and its strategies
  python3 kai_memory.py --list     your conversations, turn by turn
  python3 kai_memory.py --clear    delete your conversations

Only your own conversations are listed or deleted: the actor is your Linux user name. The memory
itself stays, so the next `python3 kai_chat.py --layer 4` starts a new conversation.
"""
import getpass
import json
import os
import sys

import boto3

import agent_kai as kai
import kai_layers
import kai_compare as kc

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "pattern1"))
kai_layers.kai = kai  # kai_layers needs the agent module for the region
ACTOR = getpass.getuser()


def _data():
    return boto3.client("bedrock-agentcore", region_name=kai.REGION)


def _sessions(c, memory_id):
    out, token = [], None
    while True:
        try:
            r = c.list_sessions(memoryId=memory_id, actorId=ACTOR, **({"nextToken": token} if token else {}))
        except c.exceptions.ResourceNotFoundException:
            return out
        out += r.get("sessionSummaries", [])
        token = r.get("nextToken")
        if not token:
            return sorted(out, key=lambda s: s["createdAt"])


def _events(c, memory_id, session):
    out, token = [], None
    while True:
        r = c.list_events(memoryId=memory_id, sessionId=session, actorId=ACTOR, includePayloads=True,
                          **({"nextToken": token} if token else {}))
        out += r.get("events", [])
        token = r.get("nextToken")
        if not token:
            return sorted(out, key=lambda e: e["eventTimestamp"])


def show(memory_id):
    m = boto3.client("bedrock-agentcore-control", region_name=kai.REGION).get_memory(memoryId=memory_id)["memory"]
    print()
    print(kc._section("Memory"))
    print(f"  {kc._c('2', 'Name:')}    {kc._c('36', m.get('name', memory_id))}")
    print(f"  {kc._c('2', 'ID:')}      {memory_id}")
    print(f"  {kc._c('2', 'Status:')}  {m.get('status')}")
    print(f"  {kc._c('2', 'Events kept for:')} {m.get('eventExpiryDuration')} days")
    strategies = m.get("strategies") or m.get("memoryStrategies") or []
    print()
    print(kc._section("Strategies"))
    if not strategies:
        print("  None. Kai uses short-term memory only: the conversation events of each session.")
        print(kc._c("2", "  A strategy would turn conversations into long-term records, such as preferences or"))
        print(kc._c("2", "  summaries. Kai doesn't need one: the facts come from SQL Server, and the trip plan"))
        print(kc._c("2", "  is rebuilt from the tool results in the session."))
    for s in strategies:
        print(f"  {kc._c('36', s.get('name', ''))}  {s.get('type', '')}  {', '.join(s.get('namespaces', []))}")


def _answer_text(blocks):
    """The answer Kai submitted (submit_answer's claims), as one line of text."""
    for b in blocks:
        use = b.get("toolUse") if isinstance(b, dict) else None
        if not use or use.get("name") != "submit_answer":
            continue
        claims = (use.get("input") or {}).get("claims", "")
        if isinstance(claims, str):
            try:
                claims = json.loads(claims)
            except ValueError:
                return claims
        items = claims if isinstance(claims, list) else [claims]
        return " ".join(str(c.get("text", "")) if isinstance(c, dict) else str(c) for c in items).strip()
    return ""


def list_conversations(memory_id):
    c = _data()
    sessions = _sessions(c, memory_id)
    print()
    print(kc._section(f"Your conversations ({ACTOR})"))
    if not sessions:
        print("  None.")
        return
    for s in sessions:
        events = _events(c, memory_id, s["sessionId"])
        # Only what you and Kai said. Tool calls and tool results are counted, not printed.
        lines, tools = [], 0
        for e in events:
            for p in e.get("payload", []):
                conv = p.get("conversational")
                if not conv:
                    continue
                text = conv.get("content", {}).get("text", "")
                try:  # Strands stores each message as JSON
                    msg = json.loads(text).get("message", {})
                    blocks = msg.get("content", [])
                    role = msg.get("role", conv.get("role", "")).lower()
                    tools += sum(1 for b in blocks if "toolUse" in b and b["toolUse"].get("name") != "submit_answer")
                    # Text next to a tool call is Kai thinking aloud ("I'll start by searching"), not an answer
                    calls_tool = any("toolUse" in b for b in blocks)
                    text = "" if calls_tool else " ".join(b["text"] for b in blocks if "text" in b and b["text"].strip() != "DONE")
                    # Kai's answer is the input of submit_answer; the text after it is only "DONE"
                    answer = _answer_text(blocks)
                    if answer:
                        text = answer
                except (ValueError, AttributeError):
                    role = conv.get("role", "").lower()
                text = " ".join(text.split("\n\n(Trip plan so far")[0].split())
                if not text or text.startswith("Your answer failed"):
                    continue
                who = kc._c("1", "You:") if role == "user" else kc._c("36", "Kai:")
                line = f"    {who} {text[:110] + ('…' if len(text) > 110 else '')}"
                # Kai may submit several drafts for one question; keep only the last one
                if role != "user" and lines and lines[-1].startswith("    " + who):
                    lines[-1] = line
                else:
                    lines.append(line)
        turns = sum(1 for l in lines if "You:" in l)
        print()
        print(f"  {kc._c('1', s['sessionId'])}  {kc._c('2', s['createdAt'].strftime('%Y-%m-%d %H:%M UTC'))}"
              f"  {kc._c('2', f'{turns} questions · {tools} tool calls')}")
        print("\n".join(lines) if lines else kc._c("2", "    (no messages)"))


def clear(memory_id):
    c = _data()
    sessions = _sessions(c, memory_id)
    deleted = 0
    for s in sessions:
        for e in _events(c, memory_id, s["sessionId"]):
            c.delete_event(memoryId=memory_id, sessionId=s["sessionId"], eventId=e["eventId"], actorId=ACTOR)
            deleted += 1
    print()
    print(kc._c("32", f"  Cleared {len(sessions)} conversation(s), {deleted} event(s), for {ACTOR}."))
    print(kc._c("2", "  The next `python3 kai_chat.py --layer 4` starts a new conversation."))


def main():
    memory_id = kai_layers._memory_id()
    actions = {"--show": show, "--list": list_conversations, "--clear": clear}
    picked = [a for a in actions if a in sys.argv]
    if picked:
        for a in picked:
            actions[a](memory_id)
        print()
        return
    import terminal_menu as menu
    options = ["Show the memory and its strategies", "List my conversations", "Clear my conversations", "Exit"]
    while True:
        print()
        i = menu.choose("Kai's memory:", options)
        if i == 3:
            print("Goodbye!")
            return
        [show, list_conversations, clear][i](memory_id)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nGoodbye!")
