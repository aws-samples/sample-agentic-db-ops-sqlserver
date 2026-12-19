"""Hybrid Search page: the Lab 3 retrieval pipeline, one stage at a time.

It runs the same code attendees run in Lab 3 (labs/pattern4): the three SQL Server
retrievers (sql/retrievers.sql), the Neptune graph retriever (graph_search.py), reciprocal
rank fusion and Cohere Rerank 3.5 (rank.py). It returns every stage, so the page can show
what each retriever found, how RRF fused the lists, and how the reranker reordered them,
with and without the graph.
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

# Lab 2 code: Pattern 4 (search), Pattern 3 (Kai) and the files they share.
LAB2_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
HYBRID_DIR = os.getenv("HYBRID_RAG_DIR", os.path.join(LAB2_DIR, "pattern4"))
for _d in (os.path.join(LAB2_DIR, "shared"), os.path.join(LAB2_DIR, "pattern3"), HYBRID_DIR):
    if _d not in sys.path:
        sys.path.insert(0, _d)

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


# ---------------------------------------------------------------- graph picture

KIND_OF = {"goodIn": "season", "hasFeature": "feature", "offersActivity": "activity", "hasStay": "stay"}


def neighborhood(destination, request=""):
    """One destination's corner of the travel graph, as nodes and edges for a picture.

    Direct neighbours: its best season, features, activities, stays, rental cars and (when the
    request names a home city) flight routes. Second hop: the concepts they connect to, such as
    an activity's class (Snorkel trip -> Water activity) or who a stay suits (-> Family).
    Concepts the request linked to are marked, so the picture shows why the graph matched."""
    name = destination.replace('"', "").replace("\\", "")
    if not graph_search._LABELS:
        graph_search._LABELS = None  # read the ontology again: the graph may have been built since
    linked = graph_search.link_concepts(request) if request else {}
    linked_uris = {u for uris in linked.values() for u in uris}
    nodes, edges = {}, []

    def node(uri, label, kind, source=None):
        n = nodes.setdefault(uri, {"id": uri, "label": label, "kind": kind, "source": source,
                                   "matched": uri in linked_uris})
        return n["id"]

    def edge(a, b, label, negative=False):
        edges.append({"from": a, "to": b, "label": label, "negative": negative})

    G = common.GRAPH
    dest = common.sparql(f'SELECT ?d ?src FROM <{G}> WHERE {{ ?d a atl:Destination ; rdfs:label "{name}" ; atl:sourceRecord ?src }}')
    if not dest:
        return {"destination": destination, "nodes": [], "edges": []}
    d = dest[0]["d"]
    node(d, destination, "destination", dest[0]["src"])

    for r in common.sparql(f"""SELECT ?p ?x ?xl ?src ?type ?typel ?fit ?unfit FROM <{G}> WHERE {{
          VALUES ?p {{ atl:goodIn atl:hasFeature atl:offersActivity atl:hasStay }}
          <{d}> ?p ?x . ?x rdfs:label ?xl .
          OPTIONAL {{ ?x atl:sourceRecord ?src }}
          OPTIONAL {{ ?x a ?type . ?type rdfs:subClassOf* atl:Activity . ?type rdfs:label ?typel .
                      FILTER(?type != atl:Activity) }}
          OPTIONAL {{ ?x atl:suitableFor ?fit }} OPTIONAL {{ ?x atl:notSuitableFor ?unfit }} }}"""):
        kind = KIND_OF[common.local(r["p"])]
        x = node(r["x"], r["xl"], kind, r.get("src"))
        edge(d, x, {"season": "best season", "feature": "has", "activity": "offers", "stay": "stay"}[kind])
        if r.get("type"):
            t = node(r["type"], r["typel"], "concept")
            edge(x, t, "is a")
            # Show the class hierarchy up to the concept the request linked (Surfing -> Water activity)
            for p in common.sparql(f"""SELECT ?sup ?supl FROM <{G}> WHERE {{ <{r['type']}> rdfs:subClassOf+ ?sup .
                    ?sup rdfs:label ?supl . FILTER(?sup != atl:Activity) }}"""):
                edge(t, node(p["sup"], p["supl"], "concept"), "is a")
        if r.get("fit"):
            edge(x, node(r["fit"], common.local(r["fit"]), "traveler"), "suits")
        if r.get("unfit"):
            edge(x, node(r["unfit"], common.local(r["unfit"]), "traveler"), "not for", negative=True)
        if kind == "season":
            for m in linked.get("month", []):
                rows = common.sparql(f"SELECT ?s FROM <{G}> WHERE {{ <{r['x']}> atl:includesMonth <{m}> . BIND(1 AS ?s) }}")
                if rows:
                    edge(x, node(m, common.local(m), "month"), "includes")

    for r in common.sparql(f"""SELECT ?car ?cl ?src ?vc ?vcl FROM <{G}> WHERE {{
          ?car atl:availableIn <{d}> ; rdfs:label ?cl ; atl:sourceRecord ?src ; atl:hasVehicleClass ?vc . ?vc rdfs:label ?vcl }}
          ORDER BY ?src LIMIT 4"""):
        c = node(r["car"], r["cl"], "car", r["src"])
        edge(d, c, "rental car")
        edge(c, node(r["vc"], r["vcl"], "concept"), "is a")

    for city in linked.get("city", []):
        months = linked.get("month", [])
        mf = f"?route atl:operatesIn <{months[0]}> ." if months else ""
        for r in common.sparql(f"""SELECT ?route ?rl ?src FROM <{G}> WHERE {{ ?route atl:fromCity <{city}> ;
              atl:toDestination <{d}> ; rdfs:label ?rl ; atl:sourceRecord ?src . {mf} }} LIMIT 1"""):
            rt = node(r["route"], r["rl"], "route", r["src"])
            edge(rt, d, "flies to")
            edge(rt, node(city, common.local(city).replace("city-", "").replace("_", " "), "city"), "from")
    return {"destination": destination, "nodes": list(nodes.values()), "edges": edges}


# ---------------------------------------------------------------- records (for the chat's citations)

RECORDS = {
    # table: (database, key column, columns shown)
    "Destinations": ("TravelAI", "destination_id", "name, country_code, climate, best_season, CAST(description AS NVARCHAR(MAX)) AS description"),
    "Activities": ("TravelAI", "activity_id", "destination_id, name, category, duration_minutes, price_usd, difficulty, CAST(tags AS NVARCHAR(400)) AS tags"),
    "Properties": ("TravelAI", "property_id", "destination_id, name, property_type, star_rating, nightly_price_usd, avg_review_score, CAST(amenities AS NVARCHAR(400)) AS amenities"),
    "Cars": ("TravelHub", "CarID", "City, Company, CarType, Model, Seats, Transmission, PricePerDay"),
    "Flights": ("TravelHub", "FlightID", "Airline, FlightNumber, OriginCity, DestCity, DepartDate, DepartTime, ArriveTime, Price, CabinClass, SeatsAvailable"),
    "Bookings": ("TravelHub", "BookingID", "TravelStartDate, TravelEndDate, TotalAmount, Status"),
    "Hotels": ("TravelHub", "HotelID", "HotelName, City, StarRating, PricePerNight"),
    "TravelHub.Activities": ("TravelHub", "ActivityID", "ActivityName, City, Price, DurationHours"),
    # Pattern 4: places near a stay (seed_bob_trip.sql)
    "Places": ("TravelAI", "place_id", "property_id, name, place_type, dog_friendly, meters"),
}


def record(record_id):
    """Read one cited record, for example Properties#15. Only the tables above, by integer key."""
    table, _, key = record_id.partition("#")
    if table == "Quote":
        return {"record": record_id, "note": "Computed by price_trip from the flight, stay and car in the trip plan: each price times the travelers, nights or days."}
    if table == "Disruption":
        return {"record": record_id, "note": "Computed by assess_flight_delay from the operations graph (new arrival, buffers, knock-on delay)."}
    if table not in RECORDS or not key.isdigit():
        return None
    db, pk, cols = RECORDS[table]
    rows = common.sql(f"SELECT {cols} FROM dbo.{table.split('.')[-1]} WHERE {pk} = %s", (int(key),), database=db)
    if not rows:
        return None
    return {"record": record_id, "database": db, "fields": {k: (_num(v) if hasattr(v, "is_finite") else str(v) if v is not None else None)
                                                            for k, v in rows[0].items()}}


# ---------------------------------------------------------------- disruption (Lab 3, use case 2)

def disruption():
    """The disrupted flight that seed_itineraries.py saved for this environment, as a chat prompt."""
    path = os.getenv("DISRUPTION_FILE", "/home/participant/.dbops_disruption")
    try:
        values = {}
        for line in open(path):
            k, _, v = line.strip().removeprefix("export ").partition("=")
            values[k] = v.strip('"')
    except OSError:
        return {"available": False}
    if not values.get("DISRUPTED_FLIGHT", "").isdigit():
        return {"available": False}
    return {"available": True, "label": values.get("DISRUPTED_LABEL", ""),
            "prompt": f"Operations alert: flight {values['DISRUPTED_FLIGHT']} ({values.get('DISRUPTED_LABEL', '')}) "
                      "is delayed 120 minutes. Who is affected and how do we recover?"}


# ---------------------------------------------------------------- evaluation (the judged queries)

_eval = {"state": "idle", "result": None, "error": None}


def _evaluate():
    import json
    judged = json.load(open(os.path.join(HYBRID_DIR, "judged_queries.json")))
    graph_ready = False
    settings = [
        ("Full-text only", ["fulltext"], False),
        ("Vector only", ["vector"], False),
        ("Fusion: fuzzy + full-text + vector", rank.SQL_RETRIEVERS, False),
        ("Fusion + rerank", rank.SQL_RETRIEVERS, True),
        ("Fusion + graph", rank.RETRIEVERS, False),
        ("Fusion + graph + rerank", rank.RETRIEVERS, True),
    ]
    retrieved = []
    for q in judged:
        g = _graph_retriever(q["query"])
        graph_ready = graph_ready or g["state"] == "ok"
        lists = {name: [h["destination"] for h in _sql_retriever(name, q["query"])["hits"]] for name in RETRIEVERS}
        lists["graph"] = [h["destination"] for h in g["hits"]]
        retrieved.append((lists, {h["destination"]: h["facts"] for h in g["hits"]}))
    rows = []
    for label, use, with_rerank in settings:
        if "graph" in use and not graph_ready:
            continue
        per_query, hits, rr = [], 0, 0.0
        for q, (lists, facts) in zip(judged, retrieved):
            fused = rank.rrf(lists, RRF_K, use)
            ranked = rank.rerank(q["query"], fused[:20], facts if "graph" in use else {}, TOP_K) if with_rerank else fused[:TOP_K]
            names = [r["destination"] for r in ranked]
            hit = bool(names) and names[0] in q["relevant"]
            hits += hit
            rr += next((1.0 / i for i, n in enumerate(names, 1) if n in q["relevant"]), 0.0)
            per_query.append({"top": names[0] if names else None, "hit": hit})
        rows.append({"setting": label, "hit_at_1": hits, "mrr": round(rr / len(judged), 2), "per_query": per_query})
    return {"queries": [{"query": q["query"], "relevant": q["relevant"], "why": q.get("why", "")} for q in judged],
            "settings": rows, "graph_ready": bool(graph_ready)}


def _run_eval():
    try:
        _eval.update(result=_evaluate(), state="done", error=None)
    except Exception as e:
        _eval.update(state="error", error=str(e)[:300])


def start_eval():
    if _eval["state"] != "running":
        _eval.update(state="running", error=None)
        _pool.submit(_run_eval)
    return eval_status()


def eval_status():
    return {"state": _eval["state"], "result": _eval["result"], "error": _eval["error"]}
