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
import kai_compare as kc  # noqa: E402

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
    total = len(judged)
    print(kc._section("Search quality"))
    print(kc._c("2", f"  {total} judged requests. A request counts when the right destination comes first."))
    print()
    misses = {}
    for name, fn in STAGES:
        print(f"  {name:<28} " + kc._c("2", "running..."), end="\r", flush=True)
        hits = 0
        for j in judged:
            got = fn(j["query"])
            if got and got[0] in j["relevant"]:
                hits += 1
            else:
                misses.setdefault(name, []).append((j["query"], got[0] if got else "nothing"))
        full = round(20 * hits / total)
        color = "32" if hits == total else ("33" if hits * 2 >= total else "31")
        bar = kc._c(color, "█" * full) + kc._c("2", "░" * (20 - full))
        print(f"  {name:<28} {bar}  " + kc._c("1;" + color, f"{hits:>2} of {total}") + " " * 10)
    last = STAGES[-1][0]
    if misses.get(last):
        print()
        print(kc._section(f"Still wrong after {last}"))
        for q, got in misses[last]:
            for line in kc._wrap(f'"{q}"', "  ", "   "):
                print(line)
            print("    " + kc._c("31", f"first result: {got}"))


if __name__ == "__main__":
    main()
