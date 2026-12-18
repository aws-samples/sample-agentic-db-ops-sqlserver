"""Show Agent Kai's answer audit from TravelHub dbo.AgentAnswerAudit.

Every answer Kai gives is stored with the records it cited and a snapshot of those records
as Kai saw them.

Usage:  python3 kai_audit.py                     # the last 5 answers
        python3 kai_audit.py Bookings#800001     # the latest answer that cites this record
        python3 kai_audit.py Bookings#800001 --last 3
"""
import argparse
import json
import re
import sys

import kai_compare as kc
from common import sql


CITE = re.compile(r"\s*\[[A-Za-z.]+#\d+\]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("record", nargs="?", help="show answers that cite this record, such as Bookings#800311")
    ap.add_argument("--last", type=int, default=None, help="how many answers (default: 1 for a record, 5 otherwise)")
    a = ap.parse_args()
    n = a.last or (1 if a.record else 5)
    cols = "AnswerID, AskedAt, Question, Answer, CitedRecords, EvidenceSnapshot, CheckPassed"
    if a.record:
        rows = sql(f"SELECT TOP ({n}) {cols} FROM dbo.AgentAnswerAudit WHERE CitedRecords LIKE %s ORDER BY AnswerID DESC",
                   (f'%"{a.record}"%',), database="TravelHub")
    else:
        rows = sql(f"SELECT TOP ({n}) {cols} FROM dbo.AgentAnswerAudit ORDER BY AnswerID DESC", database="TravelHub")
    if not rows:
        sys.exit("No answers stored yet." if not a.record else f"No stored answer cites {a.record}.")
    for r in rows:
        cited = json.loads(r["CitedRecords"])
        ok = kc._c("1;32", "check passed") if r["CheckPassed"] else kc._c("1;31", "check FAILED")
        print(kc._section(f"Answer {r['AnswerID']}"))
        print(f"  {r['AskedAt']:%Y-%m-%d %H:%M} UTC · {ok} · {len(cited)} records cited")
        for w in kc._wrap(r["Question"], "  " + kc._c("1", "Asked:  "), "          "):
            print(w)
        lines = [x for x in r["Answer"].splitlines() if x.strip()]
        if a.record:
            lines = [x for x in lines if a.record in x] or lines[:1]
        else:
            lines = lines[:2]
        for i, line in enumerate(lines):
            for w in kc._wrap(CITE.sub("", line).strip(), "  " + kc._c("1", "Kai:    ") if i == 0 else "          ", "          "):
                print(w)
        more = f" … +{len(cited) - 8} more" if len(cited) > 8 else ""
        for w in kc._wrap(", ".join(cited[:8]) + more, "  " + kc._c("1", "Cited:  "), "          "):
            print(w)
        if a.record:
            snap = json.loads(r["EvidenceSnapshot"]).get(a.record) or {}
            print()
            print("  " + kc._c("1;36", f"{a.record}") + kc._c("1", " as Kai saw it:"))
            for k, v in snap.items():
                print(f"    {kc._c('2', f'{k:<18}')} {v}")
        print()


if __name__ == "__main__":
    main()
