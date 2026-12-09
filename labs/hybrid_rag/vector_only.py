"""Run the judged queries with vector search only, and show where it falls short.

Each judged query has a right answer decided in advance (judged_queries.json).
Usage:  python3 vector_only.py
"""
import json
import os

from common import sql

HERE = os.path.dirname(os.path.abspath(__file__))

hits = 0
queries = json.load(open(os.path.join(HERE, "judged_queries.json")))
for q in queries:
    top = [r["name"] for r in sql("EXEC dbo.usp_RetrieveVector @QueryText = %s, @TopK = 3", (q["query"],))]
    ok = bool(top) and top[0] in q["relevant"]
    hits += ok
    print(f"{'right' if ok else 'WRONG'}  {q['query']}")
    print(f"       vector search: {', '.join(top)}   right answer: {', '.join(q['relevant'])}")
    if not ok:
        print(f"       needs: {q['why']}")
print(f"\nVector search ranks the right answer first for {hits} of {len(queries)} requests.")
