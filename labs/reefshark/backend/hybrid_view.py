"""Hybrid Search page: the Lab 3 retrieval pipeline, one stage at a time.

It runs the same code attendees run in Lab 3 (labs/hybrid_rag): the three SQL Server
retrievers (sql/retrievers.sql), the Neptune graph retriever (graph_search.py), reciprocal
rank fusion and Cohere Rerank 3.5 (rank.py). It returns every stage, so the page can show
what each retriever found, how RRF fused the lists, and how the reranker reordered them,
with and without the graph.
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HYBRID_DIR = os.getenv("HYBRID_RAG_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "hybrid_rag"))
if HYBRID_DIR not in sys.path:
    sys.path.insert(0, HYBRID_DIR)

import common  # noqa: E402  (Lab 3 helpers: sql(), sparql())
import graph_search  # noqa: E402
import rank  # noqa: E402

TOP_K = 5
RRF_K = 60
RETRIEVERS = {
    # name: (procedure, the column that is this retriever's own score)
    "fuzzy": ("usp_RetrieveFuzzy", "similarity"),
    "fulltext": ("usp_RetrieveFulltext", "fulltext_rank_score"),
    "vector": ("usp_RetrieveVector", "cosine_distance"),
}
_pool = ThreadPoolExecutor(max_workers=4)


def _num(v):
    try:
        f = float(v)
        return int(f) if f == int(f) else round(f, 4)
    except (TypeError, ValueError):
        return v


def _sql_retriever(name, request):
    proc, score_col = RETRIEVERS[name]
    t = time.perf_counter()
    try:
        rows = common.sql(f"EXEC dbo.{proc} @QueryText = %s, @TopK = %s", (request, TOP_K))
        hits = [{"destination": r["name"], "record": f"Destinations#{r['destination_id']}",
                 "rank": int(r["rank"]), "score": _num(r.get(score_col))} for r in rows]
        return {"hits": hits, "ms": int((time.perf_counter() - t) * 1000), "state": "ok"}
    except Exception as e:
        return {"hits": [], "ms": int((time.perf_counter() - t) * 1000), "state": "error", "error": str(e)[:300]}


def _graph_retriever(request):
    t = time.perf_counter()
    try:
        if not common.NEPTUNE_ENDPOINT:
            return {"hits": [], "ms": 0, "state": "unavailable", "error": "NEPTUNE_ENDPOINT is not set for this service."}
        if not graph_search._LABELS:
            graph_search._LABELS = None  # read the ontology again: the graph may have been built since
        concepts, ranked = graph_search.graph_search(request, TOP_K)
        if not graph_search._LABELS:
            return {"hits": [], "ms": int((time.perf_counter() - t) * 1000), "state": "not_built"}
        labels = {uri: labels[0] for uri, (_, labels) in graph_search._LABELS.items()}
        linked = [{"kind": kind, "concept": common.local(u), "label": labels.get(u, "")}
                  for kind, uris in concepts.items() for u in uris]
        hits = [{"destination": r["destination"], "rank": r["rank"], "score": _num(r["score"]),
                 "record": next((f["source"] for f in r["facts"] if f["source"].startswith("Destinations#")), None),
                 "facts": r["facts"]} for r in ranked]
        return {"hits": hits, "linked": linked, "ms": int((time.perf_counter() - t) * 1000), "state": "ok"}
    except Exception as e:
        return {"hits": [], "ms": int((time.perf_counter() - t) * 1000), "state": "error", "error": str(e)[:300]}


def _fuse_and_rerank(request, lists, facts, use):
    fused = rank.rrf(lists, RRF_K, use)
    t = time.perf_counter()
    try:
        final = rank.rerank(request, fused[:20], facts, TOP_K)
        error = None
    except Exception as e:
        final, error = [], str(e)[:300]
    ms = int((time.perf_counter() - t) * 1000)
    descriptions = rank.destination_descriptions()
    out_final = []
    for f in final:
        d = f["destination"]
        out_final.append({"destination": d, "record": f"Destinations#{descriptions.get(d, {}).get('id', '')}",
                          "relevance": f["relevance"], "fused_rank": f["fused_rank"], "parts": f["parts"],
                          "card": rank.card(d, facts), "facts": facts.get(d, [])})
    return {
        "fused": [{"destination": f["destination"], "score": round(f["score"], 4), "parts": f["parts"]} for f in fused[:8]],
        "final": out_final, "rerank_ms": ms, "rerank_error": error,
    }


def run(request):
    t0 = time.perf_counter()
    jobs = {name: _pool.submit(_sql_retriever, name, request) for name in RETRIEVERS}
    jobs["graph"] = _pool.submit(_graph_retriever, request)
    retrievers = {name: job.result() for name, job in jobs.items()}

    lists = {name: [h["destination"] for h in r["hits"]] for name, r in retrievers.items()}
    facts = {h["destination"]: h["facts"] for h in retrievers["graph"]["hits"]}
    graph_ready = retrievers["graph"]["state"] == "ok"

    without = _pool.submit(_fuse_and_rerank, request, lists, {}, rank.SQL_RETRIEVERS)
    with_graph = _pool.submit(_fuse_and_rerank, request, lists, facts, rank.RETRIEVERS) if graph_ready else None
    return {
        "query": request,
        "rrf_k": RRF_K,
        "retrievers": retrievers,
        "graph_ready": graph_ready,
        "without_graph": without.result(),
        "with_graph": with_graph.result() if with_graph else None,
        "total_ms": int((time.perf_counter() - t0) * 1000),
    }
