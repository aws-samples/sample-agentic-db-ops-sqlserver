"""Measure search quality on judged requests: how often the right destination comes first.

Each judged request (judged_requests.json) names the destinations a travel agent would accept.
Every stage runs every request; a request counts when its first result is one of them.

  traditional (LIKE)             usp_SearchLIKE: the words, as typed
  vector only                    usp_RetrieveVector: meaning only
  fuzzy + full-text + vector     usp_App_SearchDestinations: the three searches, fused with RRF
  + rerank                       the same top 8, reordered by Cohere Rerank 3.5

Usage:  python3 score_quality.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import sql  # noqa: E402
import run_search  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def like(q):
    return [r["Title"] for r in sql("EXEC dbo.usp_SearchLIKE @QueryText = %s, @TopK = 8", (q,))]


def vector(q):
    return [r["name"] for r in sql("EXEC dbo.usp_RetrieveVector @QueryText = %s, @TopK = 8", (q,))]


def hybrid(q):
    return [r["name"] for r in sql("EXEC dbo.usp_App_SearchDestinations @Search = %s, @TopK = 8", (q,))]


_desc = None
def reranked(q):
    global _desc
    _desc = _desc or {r["name"]: r["d"] for r in sql("SELECT name, CAST(description AS NVARCHAR(MAX)) AS d FROM dbo.Destinations")}
    names = hybrid(q)
    if not names:
        return []
    return [names[i] for i, _ in run_search.rerank(q, [f"{n}. {_desc[n]}" for n in names], top_n=len(names))]


STAGES = [("traditional (LIKE)", like), ("vector only", vector),
          ("fuzzy + full-text + vector", hybrid), ("+ rerank", reranked)]


def main():
    judged = json.load(open(os.path.join(HERE, "judged_requests.json")))
    print(f"{len(judged)} judged requests. Right answer first:\n")
    misses = {}
    for name, fn in STAGES:
        hits = 0
        for j in judged:
            got = fn(j["query"])
            if got and got[0] in j["relevant"]:
                hits += 1
            else:
                misses.setdefault(name, []).append(f"{j['query'][:40]!r} -> {got[0] if got else 'nothing'}")
        bar = "▓" * round(10 * hits / len(judged))
        print(f"  {name:<28} {bar:<10} {hits:>2} of {len(judged)}")
    last = STAGES[-1][0]
    if misses.get(last):
        print(f"\nStill wrong after {last}:")
        for m in misses[last]:
            print(f"  {m}")


if __name__ == "__main__":
    main()
