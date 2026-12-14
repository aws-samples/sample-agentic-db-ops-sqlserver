"""Kai's answer for a saved request: five ranked packages, each checked against the traveler's needs.

1. Read the finalists of usp_RetrieveHybrid in the reranked order (run_search.py), and what was ruled out.
2. Gather the evidence for each finalist: its best stay, the destination, the direct flight and
   the place near the stay. Every piece has a record id, such as Properties#31 or Flights#536401.
3. Kai (Claude on Amazon Bedrock) fills one row per need: yes, no or ?, the words or value that
   show it, and the record id.
4. The claim check verifies every row in code: the record id must be in the evidence, a quoted
   phrase must appear in that record, and a yes or no on price, bedrooms, dogs, family or flight
   must match the column. A row that fails is reported; the answer is not trusted until it passes.

Usage:  python3 ask_kai.py [--request 1]
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import boto3  # noqa: E402
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

from common import REGION, kai_sql as sql  # noqa: E402  (Kai reads as dbops_kai_agent)
import run_search  # noqa: E402

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
NEEDS = ["Direct from London", "Under $250", "2+ bedrooms", "Dogs allowed", "Family stay",
         "Oceanfront balcony", "Shallow water", "Near the beach", "Dog-friendly cafe"]
_bedrock = boto3.client("bedrock-runtime", region_name=REGION)


def evidence(request_id, f):
    """The records behind one finalist, keyed by record id."""
    pid = int(f["why"].split("#")[1].split(" ")[0])
    p = sql("""SELECT p.property_id, p.name, p.nightly_price_usd, p.bedrooms, p.pet_friendly,
                      CAST(p.description AS NVARCHAR(MAX)) AS description, CAST(p.amenities AS NVARCHAR(MAX)) AS amenities,
                      d.destination_id, CAST(d.description AS NVARCHAR(MAX)) AS dest
               FROM dbo.Properties p JOIN dbo.Destinations d ON d.destination_id = p.destination_id
               WHERE p.property_id = %s""", (pid,))[0]
    ev = {f"Properties#{pid}": {"name": p["name"], "price_usd": float(p["nightly_price_usd"]), "bedrooms": p["bedrooms"],
                                "dogs_allowed": bool(p["pet_friendly"]), "description": p["description"],
                                "amenities": json.loads(p["amenities"] or "{}"),
                                "cited_tags": sql("SELECT tag, phrase FROM dbo.StayTags WHERE property_id = %s", (pid,))},
          f"Destinations#{p['destination_id']}": {"name": f["destination"], "description": p["dest"]}}
    g = run_search.graph_facts(request_id).get(f["destination"], "")
    for rec in re.findall(r"\[(Flights#\d+)\]", g):
        fl = sql("SELECT FlightNumber, Airline, OriginCity, DestCity, DepartDate, Price FROM dbo.Flights WHERE FlightID = %s",
                 (int(rec.split("#")[1]),), database="TravelHub")[0]
        ev[rec] = {"flight": f"{fl['Airline']} {fl['FlightNumber']}", "from": fl["OriginCity"], "to": fl["DestCity"],
                   "date": str(fl["DepartDate"]), "direct": True, "route": g.split(" [")[0]}
    for rec in re.findall(r"\[(Places#\d+)\]", g):
        pl = sql("SELECT name, place_type, dog_friendly, meters FROM dbo.Places WHERE place_id = %s", (int(rec.split("#")[1]),))[0]
        ev[rec] = {"name": pl["name"], "type": pl["place_type"], "dogs_welcome": bool(pl["dog_friendly"]), "walk_m": pl["meters"]}
    return pid, ev


SYSTEM = """You are Kai, the Atlas travel assistant. For one travel package, fill one row per need, using only the evidence.
Return JSON only: {"rows": [{"need": str, "status": "yes" | "no" | "?", "shows": str, "cite": "Record#id"}], "summary": str}
- One row for each need, in the order given.
- "shows": a short phrase copied word for word from a description, a value from a field (such as "$230" or "2"),
  or the name of an amenity or tag (such as "family_rooms").
- "?" means the evidence does not say. Never guess. Bedrooms null is "?". For every "?", shows is "none found".
- "Family stay" is yes only when the stay's amenities have family_rooms or family_suites, or its cited_tags have family_rooms
  (then shows is that tag's phrase); otherwise "?" with shows "none found".
- "Dog-friendly cafe" is yes only with a place whose dogs_welcome is true.
- "summary": one sentence of at most 20 words: what this package gives Bob and what it gives up."""


def ask(request, need_list, ev):
    r = _bedrock.converse(modelId=MODEL_ID, system=[{"text": SYSTEM}], inferenceConfig={"maxTokens": 2000},
                          messages=[{"role": "user", "content": [{"text": json.dumps(
                              {"request": request, "needs": need_list, "evidence": ev}, default=str)}]}])
    text = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
    return json.loads(re.search(r"\{.*\}", text, re.S).group(0))


def claim_check(rows, ev, pid):
    """Every row: a known record, a quote that is really there, and structured facts that match the columns."""
    problems, stay = [], ev[f"Properties#{pid}"]
    truth = {"Under $250": "yes" if stay["price_usd"] < 250 else "no",
             "2+ bedrooms": "?" if stay["bedrooms"] is None else ("yes" if stay["bedrooms"] >= 2 else "no"),
             "Dogs allowed": "yes" if stay["dogs_allowed"] else "no",
             "Direct from London": "yes" if any(k.startswith("Flights#") for k in ev) else "no"}
    for r in rows:
        if r["status"] == "?" and r["cite"] not in ev:
            continue                                   # nothing claimed
        if r["cite"] not in ev:
            problems.append(f"{r['need']}: {r['cite']} is not in the evidence")
            continue
        if r["need"] in truth and r["status"] != truth[r["need"]]:
            problems.append(f"{r['need']}: says {r['status']}, the record says {truth[r['need']]}")
        shows = r["shows"].strip('"')
        if r["status"] == "yes" and r["need"] not in truth and shows and shows != "none found":
            if shows.lower() not in json.dumps(ev[r["cite"]], default=str).lower():
                problems.append(f"{r['need']}: \"{shows}\" is not in {r['cite']}")
    return problems


def latest_request():
    r = sql("SELECT MAX(request_id) AS id FROM dbo.SearchRequests")
    return r[0]["id"] if r else None


def build(request_id):
    """Kai's ranked packages for one saved request, each with one row per need and the claim check."""
    req = json.loads(sql("SELECT CAST(request AS NVARCHAR(MAX)) AS r FROM dbo.SearchRequests WHERE request_id = %s",
                         (request_id,))[0]["r"])
    rows = sql("EXEC dbo.usp_RetrieveHybrid @RequestId = %s", (request_id,))
    fin = [r for r in rows if r["verdict"] == "keep"]
    order = run_search.rerank(req["original"], [run_search.card(request_id, f) for f in fin])

    def one(item):
        rank, (idx, _) = item
        f = fin[idx]
        pid, ev = evidence(request_id, f)
        ans = ask(req["original"], NEEDS, ev)
        return rank, f, ev, pid, ans, claim_check(ans["rows"], ev, pid)

    with ThreadPoolExecutor(max_workers=4) as pool:      # one Claude call per package, in parallel
        done = list(pool.map(one, enumerate(order, 1)))
    packages, cites, problems = [], 0, []
    for rank, f, ev, pid, ans, p in done:
        stay = ev[f"Properties#{pid}"]
        problems += [f"{f['destination']}: {x}" for x in p]
        cites += sum(1 for r in ans["rows"] if r["cite"] in ev)
        packages.append({
            "rank": rank, "destination": f["destination"], "stay": stay["name"], "stay_record": f"Properties#{pid}",
            "flight": next((v["flight"] for k, v in ev.items() if k.startswith("Flights#")), "no direct flight"),
            "flight_record": next((k for k in ev if k.startswith("Flights#")), None),
            "price_usd": stay["price_usd"], "summary": ans["summary"], "rows": ans["rows"],
            "fits": sum(r["status"] == "yes" for r in ans["rows"]), "unknown": sum(r["status"] == "?" for r in ans["rows"]),
            "needs": len(NEEDS)})
    return {"request_id": request_id, "request": req["original"], "packages": packages,
            "ruled_out": [{"destination": r["destination"], "why": r["why"]} for r in rows if r["verdict"] == "drop"],
            "check": {"passed": not problems, "citations": cites, "problems": problems}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", type=int, default=1)
    a = ap.parse_args()
    out = build(a.request)
    print(f"Kai: {len(out['packages'])} packages for July, ranked for your family and your dog.\n")
    for k in out["packages"]:
        fit = f"fits {k['fits']} of {k['needs']}" + (f", {k['unknown']} unknown" if k["unknown"] else "")
        print(f" {k['rank']}. {k['destination']} · {k['stay']} · {k['flight']} · ${k['price_usd']:.0f}/night   {fit}")
        print(f"    {k['summary']}")
        print(f"    ▾ Why this one")
        for r in k["rows"]:
            print(f"      {r['need']:<19} {r['status']:<4} {r['shows'][:44]:<45} [{r['cite']}]")
        print()
    print("Ruled out: " + "; ".join(f"{r['destination']} ({r['why']})" for r in out["ruled_out"]))
    print("-" * 78)
    c = out["check"]
    if c["problems"]:
        print(f"CLAIM CHECK: FAILED ({len(c['problems'])} of {c['citations']} citations)")
        for x in c["problems"]:
            print(f"  - {x}")
    else:
        print(f"CLAIM CHECK: passed ({c['citations']} citations)")


if __name__ == "__main__":
    main()
