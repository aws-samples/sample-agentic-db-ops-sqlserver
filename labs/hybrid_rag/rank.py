"""Fuse four retrievers with reciprocal rank fusion (RRF), then rerank with Cohere Rerank 3.5.

Retrievers:  fuzzy, fulltext, vector  (SQL Server procedures, sql/retrievers.sql)
             graph                    (Neptune ontology, graph_search.py)

Usage:
  python3 rank.py --no-graph                 # SQL Server retrievers only (section 3)
  python3 rank.py --no-graph --eval          # judged queries, without the graph
  python3 rank.py                            # all four retrievers, graph included (section 5)
  python3 rank.py --eval                     # judged queries, every setting
  python3 rank.py "your own request"         # any of the above with your own request
"""
import json
import os
import sys

import boto3

from common import REGION, sql
from graph_search import JULIE, graph_search

RERANK_MODEL = f"arn:aws:bedrock:{REGION}::foundation-model/cohere.rerank-v3-5:0"
HERE = os.path.dirname(os.path.abspath(__file__))
SQL_RETRIEVERS = ["fuzzy", "fulltext", "vector"]
RETRIEVERS = SQL_RETRIEVERS + ["graph"]

_bedrock = boto3.client("bedrock-agent-runtime", region_name=REGION)
_descriptions = None


def destination_descriptions():
    global _descriptions
    if _descriptions is None:
        rows = sql("SELECT destination_id, name, CAST(description AS NVARCHAR(MAX)) AS description FROM Destinations")
        _descriptions = {r["name"]: {"id": r["destination_id"], "description": r["description"]} for r in rows}
    return _descriptions


def retrieve_all(request, top_k=10, with_graph=True):
    """Run the retrievers. Returns {retriever: [destination names in rank order]} and graph facts.
    With with_graph=False, Neptune is not called."""
    proc = {"fuzzy": "usp_RetrieveFuzzy", "fulltext": "usp_RetrieveFulltext", "vector": "usp_RetrieveVector"}
    lists = {}
    for name, p in proc.items():
        lists[name] = [r["name"] for r in sql(f"EXEC dbo.{p} @QueryText = %s, @TopK = %s", (request, top_k))]
    if not with_graph:
        return lists, {}
    _, graph_ranked = graph_search(request, top_k)
    lists["graph"] = [r["destination"] for r in graph_ranked]
    facts = {r["destination"]: r["facts"] for r in graph_ranked}
    return lists, facts


def rrf(lists, k=60, use=RETRIEVERS):
    """Reciprocal rank fusion: each list adds 1 / (k + rank) for every destination it returns."""
    fused = {}
    for name in use:
        for rank, dest in enumerate(lists.get(name, []), 1):
            item = fused.setdefault(dest, {"destination": dest, "score": 0.0, "parts": {}})
            item["score"] += 1.0 / (k + rank)
            item["parts"][name] = rank
    return sorted(fused.values(), key=lambda x: -x["score"])


def card(dest, facts):
    """The text the reranker reads for one destination: its description plus its graph facts."""
    text = f"{dest}. {destination_descriptions().get(dest, {}).get('description', '')}"
    if facts.get(dest):
        text += " Facts: " + "; ".join(f["fact"] for f in facts[dest])
    return text


def rerank(request, candidates, facts, top_n=5):
    """Cohere Rerank 3.5 reads the request beside each candidate card and reorders them.
    It can only reorder what fusion passed in; it cannot add a destination."""
    if not candidates:
        return []
    resp = _bedrock.rerank(
        queries=[{"type": "TEXT", "textQuery": {"text": request}}],
        sources=[{"type": "INLINE", "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": card(c["destination"], facts)}}}
                 for c in candidates],
        rerankingConfiguration={"type": "BEDROCK_RERANKING_MODEL", "bedrockRerankingConfiguration": {
            "numberOfResults": min(top_n, len(candidates)), "modelConfiguration": {"modelArn": RERANK_MODEL}}})
    out = []
    for r in resp["results"]:
        c = dict(candidates[r["index"]])
        c["relevance"] = round(r["relevanceScore"], 3)
        c["fused_rank"] = r["index"] + 1
        out.append(c)
    return out


def search(request, k=60, use=RETRIEVERS, rerank_top=20, top_n=5, with_rerank=True):
    """The full pipeline used by Agent Kai: retrieve, fuse, rerank."""
    lists, facts = retrieve_all(request, with_graph="graph" in use)
    fused = rrf(lists, k, use)
    final = rerank(request, fused[:rerank_top], facts, top_n) if with_rerank else fused[:top_n]
    return {"lists": lists, "fused": fused, "final": final, "facts": facts}


def show(request, use=RETRIEVERS):
    res = search(request, use=use)
    print(f"Request: {request}\n")
    for name in use:
        print(f"  {name:8} {', '.join(res['lists'][name][:5]) or '(none)'}")
    print(f"\nRRF fusion of {len(use)} lists (k = 60). Rank in each list shown in brackets:")
    for i, f in enumerate(res["fused"][:6], 1):
        parts = ", ".join(f"{n} #{r}" for n, r in f["parts"].items())
        print(f"  {i}. {f['destination']:12} {f['score']:.4f}  [{parts}]")
    print("\nAfter Cohere Rerank 3.5:")
    for i, f in enumerate(res["final"], 1):
        print(f"  {i}. {f['destination']:12} relevance {f['relevance']:.3f}  (fusion rank {f['fused_rank']})")


def evaluate(with_graph=True):
    judged = json.load(open(os.path.join(HERE, "judged_queries.json")))
    settings = [
        ("full-text only", dict(use=["fulltext"], with_rerank=False)),
        ("vector only", dict(use=["vector"], with_rerank=False)),
        ("SQL fusion (fuzzy+full-text+vector)", dict(use=SQL_RETRIEVERS, with_rerank=False)),
        ("SQL fusion + rerank", dict(use=SQL_RETRIEVERS, with_rerank=True)),
    ]
    if with_graph:
        settings += [
            ("SQL fusion + graph", dict(use=RETRIEVERS, with_rerank=False)),
            ("SQL fusion + graph + rerank", dict(use=RETRIEVERS, with_rerank=True)),
        ]
    cache = {}
    print(f"{'Setting':38} hit@1   MRR@5")
    for label, opts in settings:
        hits, rr = 0, 0.0
        for q in judged:
            if q["query"] not in cache:
                cache[q["query"]] = retrieve_all(q["query"], with_graph=with_graph)
            lists, facts = cache[q["query"]]
            fused = rrf(lists, 60, opts["use"])
            ranked = rerank(q["query"], fused[:20], facts) if opts["with_rerank"] else fused[:5]
            names = [r["destination"] for r in ranked[:5]]
            hits += bool(names) and names[0] in q["relevant"]
            rr += next((1.0 / i for i, n in enumerate(names, 1) if n in q["relevant"]), 0.0)
        print(f"{label:38} {hits}/{len(judged)}    {rr / len(judged):.2f}")

    if not with_graph:
        return
    # Which queries the graph fixed: first result with SQL fusion alone vs. with the graph added
    print("\nFirst result per query, SQL fusion -> + graph:")
    for q in judged:
        lists, facts = cache[q["query"]]
        before = (rrf(lists, 60, SQL_RETRIEVERS) or [{"destination": "-"}])[0]["destination"]
        after = (rrf(lists, 60, RETRIEVERS) or [{"destination": "-"}])[0]["destination"]
        mark = "fixed by graph" if before not in q["relevant"] and after in q["relevant"] else ""
        print(f"  {q['query'][:58]:58} {before:11} -> {after:11} {mark}")


if __name__ == "__main__":
    args = sys.argv[1:]
    with_graph = "--no-graph" not in args
    words = [a for a in args if a not in ("--eval", "--no-graph")]
    if "--eval" in args:
        evaluate(with_graph)
    else:
        show(" ".join(words) or JULIE, RETRIEVERS if with_graph else SQL_RETRIEVERS)
