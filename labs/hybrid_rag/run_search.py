"""Run one stage of Bob's search for a saved request and print it.

  --stage rank     usp_RetrieveHybrid: four searches, the rules, then RRF fusion in SQL Server
  --stage rerank   the same finalists, reordered by Cohere Rerank 3.5 on Amazon Bedrock, which reads
                   Bob's original sentence beside one card per finalist

Usage:  python3 run_search.py --stage rank
        python3 run_search.py --stage rerank [--request 1]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boto3  # noqa: E402

from common import REGION, kai_sql as sql  # noqa: E402  (Kai reads as dbops_kai_agent)

RERANK_MODEL = f"arn:aws:bedrock:{REGION}::foundation-model/cohere.rerank-v3-5:0"
_bedrock = boto3.client("bedrock-agent-runtime", region_name=REGION)


def finalists(request_id):
    """Rows of usp_RetrieveHybrid that passed the rules, in RRF order."""
    rows = sql("EXEC dbo.usp_RetrieveHybrid @RequestId = %s", (request_id,))
    return [r for r in rows if r["verdict"] == "keep"]


def card(request_id, f):
    """The text the reranker reads for one finalist: the destination, its best stay, its graph facts."""
    d = sql("""SELECT d.description AS dest, p.name AS stay, p.description AS stay_text
               FROM dbo.Destinations d
               JOIN dbo.Properties p ON p.destination_id = d.destination_id
               WHERE d.name = %s AND p.property_id = %s""",
            (f["destination"], int(f["why"].split("#")[1].split(" ")[0])))[0]
    text = f"{f['destination']}. {d['dest']} Stay: {d['stay']}. {d['stay_text'] or ''}"
    graph = graph_facts(request_id).get(f["destination"])
    return text + (f" Facts: {graph}" if graph else "")


_facts = {}
def graph_facts(request_id):
    if request_id not in _facts:
        r = json.loads(sql("SELECT CAST(request AS NVARCHAR(MAX)) AS r FROM dbo.SearchRequests WHERE request_id = %s",
                           (request_id,))[0]["r"])["queries"]["graph"]
        rows = sql("EXEC dbo.usp_RetrieveGraph @FlightFrom = %s, @Month = %s, @Near = %s",
                   (r["flight_from"], r["month"], r["near"]))
        _facts[request_id] = {g["name"]: f"{g['direct_flights']} direct flights from {r['flight_from']} [{g['flight_record']}]"
                                         + (f"; {g['near']}, {g['walk_m']} m from the stay [{g['place_record']}]" if g["near"] else "")
                              for g in rows}
    return _facts[request_id]


def rerank(sentence, cards, top_n=5):
    """Cohere Rerank 3.5 reads the request beside each card and returns them in a new order.
    It can only reorder what it was given; it cannot add a destination."""
    if not cards:
        print("  (no finalists to rerank: every destination was dropped. Run ./lab_state.sh status)")
        return []
    resp = _bedrock.rerank(
        queries=[{"type": "TEXT", "textQuery": {"text": sentence}}],
        sources=[{"type": "INLINE", "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": c}}} for c in cards],
        rerankingConfiguration={"type": "BEDROCK_RERANKING_MODEL", "bedrockRerankingConfiguration": {
            "numberOfResults": min(top_n, len(cards)), "modelConfiguration": {"modelArn": RERANK_MODEL}}})
    return [(r["index"], r["relevanceScore"]) for r in resp["results"]]


def parts(f):
    return ", ".join(f"{n} #{f[n]}" for n in ("fuzzy", "fulltext", "vector", "graph") if f[n] is not None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["rank", "rerank"], required=True)
    ap.add_argument("--request", type=int, default=1)
    a = ap.parse_args()

    fin = finalists(a.request)
    print(f"RRF fusion (k = 60), finalists of request {a.request}:")
    for i, f in enumerate(fin, 1):
        print(f"  {i}. {f['destination']:<10} {float(f['rrf']):.4f}   [{parts(f)}]")
    if a.stage == "rank":
        return

    sentence = json.loads(sql("SELECT CAST(request AS NVARCHAR(MAX)) AS r FROM dbo.SearchRequests WHERE request_id = %s",
                              (a.request,))[0]["r"])["original"]
    print("\nAfter Cohere Rerank 3.5 (reads Bob's sentence and one card per finalist):")
    for i, (idx, score) in enumerate(rerank(sentence, [card(a.request, f) for f in fin]), 1):
        print(f"  {i}. {fin[idx]['destination']:<10} relevance {score:.3f}   (fusion rank {idx + 1})")


if __name__ == "__main__":
    main()
