"""Agree Bob's intent with Kai before any search runs, then save it as one query per search.

1. Kai (Claude on Amazon Bedrock) reads Bob's request and a short profile of the data: which
   facts are recorded and which are not. It asks clarifying questions and warns about gaps.
2. Bob answers. Kai writes the contract: where, when, who, must, want.
3. Kai rewrites the contract as JSON: a query for each search, and the facets for the filter.
   The JSON is checked field by field. If the check fails, every search gets Bob's whole
   sentence and no facets apply: search gets worse, but it never stops.
4. The request is saved in dbo.SearchRequests. usp_RetrieveHybrid reads it by its id.

Usage:  python3 prepare_request.py                      Bob's request; you answer Kai's questions
        python3 prepare_request.py --answers "Yes|Any, if the flight is direct|Must-have" --yes
        python3 prepare_request.py "your own request"
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boto3  # noqa: E402

from common import REGION, sql  # noqa: E402

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
BOB = ("Family beach trip in Europe in July, flying direct from London. Thinking Barcelna, Lisbon or a Greek island. "
       "We'd love an oceanfront balcony, shallow water safe for our toddler, and a place within a 10-minute walk "
       "of the beach. Under $250 a night with 2+ bedrooms. Our dog comes too, so ideally near a dog-friendly beach cafe.")

QUERY_KEYS = {"fuzzy": str, "fulltext": str, "vector": str, "graph": dict}
GRAPH_KEYS = {"flight_from": str, "direct": bool, "month": int, "near": str}
FACET_KEYS = {"region": str, "max_price": (int, float), "min_bedrooms": int, "pet_friendly": bool, "family_allowed": bool}

_bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def ask_model(system, prompt):
    r = _bedrock.converse(modelId=MODEL_ID, system=[{"text": system}],
                          messages=[{"role": "user", "content": [{"text": prompt}]}],
                          inferenceConfig={"maxTokens": 1500})
    text = "".join(b.get("text", "") for b in r["output"]["message"]["content"])   # skip reasoning blocks
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0)) if m else {}


def data_profile():
    """What the data records, so Kai can warn before it searches."""
    p = sql("""SELECT COUNT(*) AS stays, SUM(CASE WHEN bedrooms IS NULL THEN 0 ELSE 1 END) AS with_bedrooms,
                      SUM(CASE WHEN pet_friendly IS NULL THEN 0 ELSE 1 END) AS with_pets
               FROM dbo.Properties WHERE is_active = 1""")[0]
    return {
        "stays": p["stays"],
        "bedrooms recorded": f"{p['with_bedrooms']} of {p['stays']} stays",
        "dogs allowed recorded": f"{p['with_pets']} of {p['stays']} stays",
        "walking distance to the beach": "no column; only what a stay's description says",
        "flights": "direct flights by origin city, destination and month (graph)",
        "places near a stay": "beach bars, cafes and tavernas, with dogs welcome and walk in meters (graph)",
        "destination names in the data": [r["name"] for r in sql("SELECT name FROM dbo.Destinations ORDER BY name")],
    }


CONTRACT_SYSTEM = """You are Kai, the Atlas travel assistant. Before any search runs, agree the traveler's intent.
Return JSON only:
{"questions": [up to 3 short questions, each about something ambiguous in the request],
 "warnings": [up to 2 short warnings, each about a request detail the data profile says is not recorded or only partly recorded]}
Ask only what changes the search: a name that may be misspelled, a vague place, whether a number is a must-have.
Write each warning as what you will do about it, in one sentence."""

REQUEST_SYSTEM = """You are Kai, the Atlas travel assistant. Turn the agreed request into one query per search.
Return JSON only, with exactly these fields:
{"contract": {"where": str, "when": str, "who": str, "must": str, "want": str},
 "queries": {
   "fuzzy":    "place names as the traveler typed them, typos kept, space separated",
   "fulltext": "the exact words a listing would use for the most specific stay feature",
   "vector":   "one sentence of what the trip should feel like, for meaning search",
   "graph":    {"flight_from": city, "direct": true or false, "month": 1-12, "near": "the place type to be near, with its condition"}},
 "facets": {"region": "Europe" or "", "max_price": number, "min_bedrooms": integer, "pet_friendly": bool, "family_allowed": bool}}
Facets are hard rules only: the traveler's must-haves. Wants go in the queries."""


def check(req):
    """Every field present, of the right type, and no unknown field."""
    errors = []
    def fields(obj, spec, where):
        if not isinstance(obj, dict):
            return errors.append(f"{where} is not an object")
        for k in set(obj) - set(spec):
            errors.append(f"unknown field {where}.{k}")
        for k, t in spec.items():
            if k not in obj:
                errors.append(f"missing {where}.{k}")
            elif not isinstance(obj[k], t) or (t is int and isinstance(obj[k], bool)):
                errors.append(f"{where}.{k} has the wrong type")
    fields(req.get("queries"), QUERY_KEYS, "queries")
    if isinstance(req.get("queries"), dict) and isinstance(req["queries"].get("graph"), dict):
        fields(req["queries"]["graph"], GRAPH_KEYS, "queries.graph")
        if not 1 <= int(req["queries"]["graph"].get("month") or 0) <= 12:
            errors.append("queries.graph.month is not 1-12")
    fields(req.get("facets"), FACET_KEYS, "facets")
    return errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("request", nargs="?", default=BOB)
    ap.add_argument("--answers", help="answers to Kai's questions, separated by |")
    ap.add_argument("--yes", action="store_true", help="accept the contract without asking")
    a = ap.parse_args()

    print(f"Bob:  {a.request}\n")
    profile = data_profile()
    pre = ask_model(CONTRACT_SYSTEM, json.dumps({"request": a.request, "data profile": profile}))
    qs, warnings = pre.get("questions", [])[:3], pre.get("warnings", [])[:2]
    given = a.answers.split("|") if a.answers else []
    qa = []
    if qs:
        print(f"Kai:  Before I search, {len(qs)} quick check{'s' if len(qs) > 1 else ''}.")
    for i, q in enumerate(qs):
        print(f"      {i + 1}. {q}")
        ans = given[i].strip() if i < len(given) else input("Bob:  ").strip()
        if i < len(given):
            print(f"Bob:  {ans}")
        qa.append({"question": q, "answer": ans})
    if warnings:
        n = {1: "One thing", 2: "Two things"}[len(warnings)]
        print(f"\nKai:  {n} to know before I search:")
        for w in warnings:
            print(f"      - {w}")

    req = ask_model(REQUEST_SYSTEM, json.dumps({"request": a.request, "clarifications": qa, "warnings": warnings}))
    c = req.pop("contract", {})
    print("\nCONTRACT")
    for k in ("where", "when", "who", "must", "want"):
        print(f"  {k:<7} {c.get(k, '')}")
    if not a.yes and input("Search with this? [y/n] ").strip().lower() != "y":
        print("Not saved. Run again to change the answers.")
        return
    if a.yes:
        print("Search with this? [y/n] y")

    errors = check(req)
    if errors:
        print("\nCHECK: failed (" + "; ".join(errors[:4]) + ")\n       Falling back: Bob's sentence for every search, no facets.")
        req = {"queries": {"fuzzy": a.request, "fulltext": a.request, "vector": a.request,
                           "graph": {"flight_from": "", "direct": False, "month": 1, "near": ""}}, "facets": {}}
    req["bedrooms_unknown"] = "keep"
    req["clarifications"] = qa
    req["original"] = a.request
    print("\n" + json.dumps({k: req[k] for k in ("queries", "facets")}, indent=2))
    rid = sql("INSERT dbo.SearchRequests (request) OUTPUT inserted.request_id VALUES (%s)", (json.dumps(req),))[0]["request_id"]
    if not errors:
        print("CHECK: passed (all fields valid)", end=" · ")
    print(f"saved as request {rid} in dbo.SearchRequests")


if __name__ == "__main__":
    main()
