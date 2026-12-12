"""Show Agent Kai's answer audit from TravelHub dbo.AgentAnswerAudit.

Every answer Kai gives is stored with the records it cited and a snapshot of those records
as Kai saw them.

Usage:  python3 kai_audit.py                     # the last 5 answers
        python3 kai_audit.py Bookings#800001     # answers that cite this record
"""
import json
import sys

from common import sql


def main():
    record = sys.argv[1] if len(sys.argv) > 1 else None
    if record:
        rows = sql("SELECT TOP (5) AnswerID, AskedAt, Question, Answer, CitedRecords, EvidenceSnapshot, CheckPassed "
                   "FROM dbo.AgentAnswerAudit WHERE CitedRecords LIKE %s ORDER BY AnswerID DESC",
                   (f'%"{record}"%',), database="TravelHub")
    else:
        rows = sql("SELECT TOP (5) AnswerID, AskedAt, Question, Answer, CitedRecords, EvidenceSnapshot, CheckPassed "
                   "FROM dbo.AgentAnswerAudit ORDER BY AnswerID DESC", database="TravelHub")
    if not rows:
        sys.exit("No answers stored yet." if not record else f"No stored answer cites {record}.")
    for r in rows:
        cited = json.loads(r["CitedRecords"])
        print(f"Answer {r['AnswerID']}  {r['AskedAt']:%Y-%m-%d %H:%M} UTC  check {'passed' if r['CheckPassed'] else 'FAILED'}")
        print(f"  Asked:  {r['Question'][:160]}")
        print(f"  Answer: {r['Answer'][:240]}{'...' if len(r['Answer']) > 240 else ''}")
        print(f"  Cited:  {', '.join(cited) or '(none)'}")
        if record:
            snap = json.loads(r["EvidenceSnapshot"]).get(record)
            print(f"  {record} as Kai saw it: {json.dumps(snap, default=str)[:400]}")
        print()


if __name__ == "__main__":
    main()
