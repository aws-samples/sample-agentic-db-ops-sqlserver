"""Operations alert for the travel desk: Kai assesses a delayed flight and writes a cited recovery plan.

1. Kai (Claude on Amazon Bedrock) gets the alert and one tool, assess_flight_delay. The tool runs the
   three fixed openCypher queries (ops/disruption.py): missed connections, the next rotation, and
   rebooking options with seats. It only reads the graph.
2. Kai writes the recovery plan. Every line ends with the record ids it relies on.
3. The claim check, in code, verifies that every cited record is in the tool result, that every
   time and every number of minutes in a line is in the records that line cites, and that every
   booking on the flight is covered.

Usage:  python3 ops/desk_alert.py --flight $DISRUPTED_FLIGHT --delay 120
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boto3  # noqa: E402

import disruption  # noqa: E402
from common import REGION, kai_sql  # noqa: E402

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
_bedrock = boto3.client("bedrock-runtime", region_name=REGION)
CITE = r"\[([A-Za-z.]+#\d+)\]"

SYSTEM = """You are Kai, the Atlas travel assistant, writing for the travel desk. Call assess_flight_delay once, then
write the recovery plan from its result only:
- one line on the delayed flight and its new arrival;
- one line per booking on the flight: the connection it misses (or that it ends here), the hotel night and tour
  at risk, and the earliest rebooking option with its arrival;
- one line per next rotation that inherits delay.
Every line ends with the record ids it relies on, each in its own brackets, such as [Bookings#800311] [Flights#73320].
Use the record ids and times exactly as the tool gives them. Computed values (new arrival, minimum connection) cite
the record named in the result's "record" field (Disruption#...). Do not change any booking: the last line asks the desk which rebookings to make.
Return JSON only: {"plan": [str], "ask": str}"""

TOOL = {"toolSpec": {"name": "assess_flight_delay",
                     "description": "Read the operations graph for one delayed flight: bookings and missed connections, "
                                    "the hotel night and tour each holds, the next rotation, and rebooking options with seats.",
                     "inputSchema": {"json": {"type": "object", "required": ["flight_id", "delay_minutes"],
                                              "properties": {"flight_id": {"type": "integer"},
                                                             "delay_minutes": {"type": "integer"}}}}}}


def evidence(r):
    """Every record in the tool result, with the facts the result gives about it."""
    f, did = r["delayed_flight"], r["delayed_flight"]["record"].split("#")[1]
    ev = {f["record"]: f,
          f"Disruption#{did}": {k: r[k] for k in ("delay_minutes", "new_arrival", "minimum_connection_minutes")}}
    for b in r["bookings"]:
        ev[b["booking"]] = {k: v for k, v in b.items() if k != "rebooking_options"}
        ev[b["hotelRecord"]] = {"hotel": b["hotel"]}
        ev[b["tourRecord"]] = {"tour": b["tour"]}
        for o in b.get("rebooking_options", []):
            for rec in o["records"].split(" + "):
                ev.setdefault(rec, o)
    for t in r["next_rotations"]:
        ev[t["flight"]] = t
    return ev


def claim_check(lines, ev, r):
    problems, cites = [], []
    for line in lines:
        cited = re.findall(CITE, line)
        cites += cited
        problems += [f"{c} is not in the tool result" for c in cited if c not in ev]
        facts = " ".join(json.dumps(ev.get(c, {})) for c in cited)
        for tm in re.findall(r"\b\d{1,2}:\d{2}\b", line):
            if tm.zfill(5) not in facts:
                problems.append(f"{tm} is not in the records cited by: {line[:60]}...")
        for m in re.findall(r"\b(\d+)[- ]minutes?\b", line):
            if not re.search(rf"(?<![\d:]){m}(?![\d:])", facts):
                problems.append(f"{m} minutes is not in the records cited by: {line[:60]}...")
    missing = [b["booking"] for b in r["bookings"] if b["booking"] not in cites]
    problems += [f"{b} is not covered" for b in missing]
    return problems, cites


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flight", type=int, required=True)
    ap.add_argument("--delay", type=int, required=True, help="minutes")
    a = ap.parse_args()

    alert = f"Operations alert: flight {a.flight} is delayed {a.delay} minutes. Who is affected and how do we recover?"
    print("=" * 78 + f"\nAGENT KAI · travel desk\n  {alert}\n" + "=" * 78)
    messages = [{"role": "user", "content": [{"text": alert}]}]
    trace, result = [], None
    for _ in range(4):
        r = _bedrock.converse(modelId=MODEL_ID, system=[{"text": SYSTEM}], messages=messages,
                              toolConfig={"tools": [TOOL]}, inferenceConfig={"maxTokens": 4000})
        msg = r["output"]["message"]
        messages.append(msg)
        uses = [c["toolUse"] for c in msg["content"] if "toolUse" in c]
        if not uses:
            break
        replies = []
        for u in uses:
            t0 = time.time()
            result = json.loads(json.dumps(disruption.assess(int(u["input"]["flight_id"]), int(u["input"]["delay_minutes"])), default=str))
            if "error" not in result:      # computed values (new arrival, minimum connection) have their own record
                result["record"] = f"Disruption#{result['delayed_flight']['record'].split('#')[1]}"
            trace.append(f"assess_flight_delay  {u['input']['flight_id']}, {u['input']['delay_minutes']}   {(time.time() - t0) * 1000:,.0f} ms")
            replies.append({"toolResult": {"toolUseId": u["toolUseId"], "content": [{"json": result}]}})
        messages.append({"role": "user", "content": replies})
    if not result or "error" in result:
        sys.exit((result or {}).get("error", "Kai did not call assess_flight_delay."))

    text = "".join(c.get("text", "") for c in msg["content"])
    ans = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    print("PLAN")
    for line in ans["plan"]:
        print(f"  - {line}")
    print(f"\n  {ans['ask']}")
    print("-" * 78 + "\nTOOL TRACE")
    for i, t in enumerate(trace, 1):
        print(f"  {i}. {t}")
    problems, cites = claim_check(ans["plan"], evidence(result), result)
    print("-" * 78)
    print(f"CLAIM CHECK: {'passed' if not problems else 'FAILED'} ({len(cites)} citations, "
          f"{len(result['bookings'])} of {len(result['bookings'])} bookings covered)" if not problems else
          f"CLAIM CHECK: FAILED ({len(cites)} citations)")
    for p in problems:
        print(f"  - {p}")
    audit_answer(alert, "\n".join(ans["plan"] + [ans["ask"]]), cites, evidence(result), problems)


def audit_answer(question, answer, cites, ev, problems):
    """Store the plan in TravelHub dbo.AgentAnswerAudit, so kai_audit.py can find it by any record it cites.
    The Kai login has INSERT on that table only. A failure here is printed and never blocks the plan."""
    cited = list(dict.fromkeys(cites))
    try:
        kai_sql("INSERT INTO dbo.AgentAnswerAudit (SessionID, Question, Answer, CitedRecords, EvidenceSnapshot, CheckPassed, CheckResult) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (str(__import__("uuid").uuid4()), question, answer, json.dumps(cited),
                 json.dumps({c: ev.get(c) for c in cited}, default=str), 0 if problems else 1,
                 ("passed" if not problems else "; ".join(problems))[:2000]), database="TravelHub")
    except Exception as e:
        print(f"answer audit skipped: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
