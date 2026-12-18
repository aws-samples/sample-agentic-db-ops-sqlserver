"""Operations alert for the travel desk: Kai assesses a delayed flight and writes a cited recovery plan.

1. Kai (Claude on Amazon Bedrock) gets the alert and one tool, assess_flight_delay. The tool runs the
   three fixed openCypher queries (ops/disruption.py): missed connections, the next rotation, and
   rebooking options with seats. It only reads the graph.
2. Kai writes the recovery plan. Every line ends with the record ids it relies on.
3. The claim check, in code, verifies that every cited record is in the tool result, that every
   time and every number of minutes in a line is in the records that line cites, and that every
   booking on the flight is covered.

Usage:  python3 ops/desk_alert.py              the flight seed_itineraries.py picked, 120 minutes late
        python3 ops/desk_alert.py --delay 40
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
import kai_compare as kc  # noqa: E402
from inject_delay import saved_flight  # noqa: E402
from common import REGION, kai_sql  # noqa: E402

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
_bedrock = boto3.client("bedrock-runtime", region_name=REGION)
CITE = r"\[([A-Za-z.]+#\d+)\]"
SHOW_BOOKINGS = 6   # booking lines shown on screen; --all shows every one

SYSTEM = """You are Kai, the Atlas travel assistant, writing for the travel desk. Call assess_flight_delay once, then
write the recovery plan from its result only:
- one line on the delayed flight and its new arrival;
- one line per booking on the flight: the connection it misses (or that it ends here), the hotel night and tour
  at risk, and the earliest rebooking option with its arrival;
- one line per next rotation that inherits delay.
Keep each line short, at most 20 words before the record ids, for example:
"Bookings#800311 misses LH4954 to Santorini; hotel night and tour at risk; rebook DL4607 via Bali, arrives Jul 11 06:57"
Every line ends with the record ids it relies on, each in its own brackets, such as [Bookings#800311] [Flights#73320].
Use the record ids and times exactly as the tool gives them. Computed values (new arrival, minimum connection) cite
the record named in the result's "record" field (Disruption#...). Do not change any booking. "ask" is one short sentence asking the desk which rebookings to make.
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
    ap.add_argument("--flight", type=int, default=saved_flight())
    ap.add_argument("--delay", type=int, default=120, help="minutes late (default 120)")
    ap.add_argument("--all", action="store_true", help="show every booking line of the plan")
    a = ap.parse_args()
    if not a.flight:
        sys.exit("No flight picked yet. Run: cd /workshop/labs/hybrid_rag/ops && python3 seed_itineraries.py")

    alert = f"Operations alert: flight {a.flight} is delayed {a.delay} minutes. Who is affected and how do we recover?"
    print(kc._section("Alert to Kai"))
    print(kc._c("2", "  From: travel desk (sent by desk_alert.py)"))
    print("  " + kc._c("1", alert))
    print("  " + kc._c("1;33", "Kai calls assess_flight_delay, then writes the plan: about a minute..."))
    print()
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
    print(kc._section("Kai's recovery plan"))
    shown, hidden = [], 0
    for line in ans["plan"]:
        is_booking = re.sub(CITE, "", line).lstrip().startswith("Bookings#")
        if is_booking and not a.all and sum(1 for x in shown if x[1]) >= SHOW_BOOKINGS:
            hidden += 1
            if hidden == 1:
                shown.append((None, False))      # where the "more" note goes
            continue
        shown.append((line, is_booking))
    for line, _ in shown:
        if line is None:
            print(kc._c("2", f"  … {hidden} more booking line{'s' if hidden > 1 else ''}, all checked below. To see them: --all"))
            continue
        n = len(re.findall(CITE, line))
        text = re.sub(r"\s*" + CITE, "", line).strip()
        text = re.sub(r"(Bookings#\d+)", lambda m: kc._c("36", m.group(1)), text)
        text = re.sub(r"\b(misses|MISSED|late)\b", lambda m: kc._c("31", m.group(1)), text)
        tag = kc._c("2", f"  · {n} record{'s' if n != 1 else ''}")
        lines = kc._wrap(text + tag, "  • ", "    ")
        for w in lines:
            print(w)
    print()
    for w in kc._wrap(re.sub(r"\s*" + CITE, "", ans["ask"]), "  " + kc._c("1", "Kai: "), "        "):
        print(w)
    print()
    print(kc._section("Tool trace"))
    for i, t in enumerate(trace, 1):
        print(kc._c("2", f"  {i}. {t}"))
    problems, cites = claim_check(ans["plan"], evidence(result), result)
    print()
    print(kc._section("Claim check"))
    if not problems:
        print("  " + kc._c("1;32", f"PASSED: {len(cites)} citations, {len(result['bookings'])} of {len(result['bookings'])} bookings covered"))
    else:
        print("  " + kc._c("1;31", f"FAILED: {len(problems)} problems in {len(cites)} citations"))
    for p in problems:
        print(kc._c("31", f"  - {p}"))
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
