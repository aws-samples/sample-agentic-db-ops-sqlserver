"""Graph retrieval over the travel ontology in Amazon Neptune.

link_concepts(): map the words in a request to ontology concepts, using the
                 rdfs:label and skos:altLabel values stored in the ontology.
graph_search():  rank destinations by how many linked concepts the graph confirms,
                 and return every supporting fact with the SQL record behind it.

Usage:  python3 graph_search.py "family beach trip in July, kids love the water"
"""
import re
import sys

from common import GRAPH, local, sparql

JULIE = ("Eco-friendly beach trip in Santorni for my family in July, flying from London. "
        "Kids love being in the water, and we need a rental car for our gear.")

_LABELS = None


def concept_labels():
    """All concepts with their labels: {concept_uri: (kind, [labels])}."""
    global _LABELS
    if _LABELS is None:
        rows = sparql(f"""
          SELECT ?c ?kind ?label FROM <{GRAPH}> WHERE {{
            {{ ?c rdfs:subClassOf* atl:Activity . BIND("activity" AS ?kind) }}
            UNION {{ ?c a atl:TravelerType . BIND("traveler" AS ?kind) }}
            UNION {{ ?c a atl:Feature . BIND("feature" AS ?kind) }}
            UNION {{ ?c a atl:Month . BIND("month" AS ?kind) }}
            UNION {{ ?c a atl:VehicleClass . BIND("vehicle" AS ?kind) }}
            UNION {{ BIND(atl:RentalCar AS ?c) BIND("vehicle" AS ?kind) }}
            UNION {{ ?c a atl:City . BIND("city" AS ?kind) }}
            {{ ?c rdfs:label ?label }} UNION {{ ?c skos:altLabel ?label }}
          }}""")
        _LABELS = {}
        for r in rows:
            if r["c"].endswith("#Activity"):
                continue  # too generic to link
            _LABELS.setdefault(r["c"], (r["kind"], []))[1].append(r["label"].lower())
    return _LABELS


def link_concepts(text):
    """Return {kind: [concept_uri, ...]} for the concepts mentioned in the request."""
    text = " " + re.sub(r"[^a-z0-9\- ]", " ", text.lower()) + " "
    found = {}
    for uri, (kind, labels) in concept_labels().items():
        # A home city counts only after "from", so naming a destination is not read as an origin.
        prefix = "from " if kind == "city" else ""
        if any(re.search(rf"(?<![a-z]){re.escape(prefix + l)}(?![a-z])", text) for l in labels):
            found.setdefault(kind, []).append(uri)
    return found


def _add(results, dest, label, points, fact, source):
    r = results.setdefault(dest, {"destination": label, "score": 0.0, "facts": [], "_seen": set()})
    if (fact, source) in r["_seen"]:
        return
    r["_seen"].add((fact, source))
    r["score"] += points
    r["facts"].append({"fact": fact, "source": source})


def graph_search(text, top_k=5):
    concepts = link_concepts(text)
    results = {}

    for month in concepts.get("month", []):
        # Every destination is checked: a month outside its best season counts against it.
        for r in sparql(f"""SELECT ?d ?dl ?sl ?src ?inSeason FROM <{GRAPH}> WHERE {{
              ?d atl:goodIn ?s . ?s rdfs:label ?sl . ?d rdfs:label ?dl ; atl:sourceRecord ?src .
              BIND(EXISTS {{ ?s atl:includesMonth <{month}> }} AS ?inSeason) }}"""):
            if r["inSeason"] == "true":
                _add(results, r["d"], r["dl"], 1.0, f"best in {local(month)}: {r['sl']}", r["src"])
            else:
                _add(results, r["d"], r["dl"], -1.0, f"{local(month)} is outside its best season, {r['sl']}", r["src"])

    for feature in concepts.get("feature", []):
        for r in sparql(f"""SELECT ?d ?dl ?src FROM <{GRAPH}> WHERE {{
              {{ ?d atl:hasFeature <{feature}> }} UNION {{ ?d atl:hasStay ?st . ?st atl:hasFeature <{feature}> }}
              ?d rdfs:label ?dl ; atl:sourceRecord ?src }}"""):
            _add(results, r["d"], r["dl"], 1.0, f"has feature {local(feature)}", r["src"])

    travelers = concepts.get("traveler", [])
    for cls in concepts.get("activity", []):
        rows = sparql(f"""SELECT ?d ?dl ?a ?al ?type ?src ?fit ?unfit FROM <{GRAPH}> WHERE {{
              ?a a ?type . ?type rdfs:subClassOf* <{cls}> .
              ?a atl:inDestination ?d ; rdfs:label ?al ; atl:sourceRecord ?src . ?d rdfs:label ?dl .
              OPTIONAL {{ ?a atl:suitableFor ?fit }} OPTIONAL {{ ?a atl:notSuitableFor ?unfit }} }}""")
        for r in rows:
            note = f"offers {r['al']} ({local(r['type'])} is a {local(cls)})"
            points = 1.0
            if travelers and r.get("unfit") in travelers:
                note += f", but not suitable for {local(r['unfit'])}"
                points = 0.25
            elif travelers and r.get("fit") in travelers:
                note += f", suitable for {local(r['fit'])}"
                points = 1.5
            _add(results, r["d"], r["dl"], points, note, r["src"])

    for t in travelers:
        for r in sparql(f"""SELECT ?d ?dl ?x ?xl ?src ?ok (GROUP_CONCAT(DISTINCT ?am; separator=", ") AS ?amenities)
              FROM <{GRAPH}> WHERE {{
              ?d (atl:offersActivity|atl:hasStay) ?x . ?x rdfs:label ?xl ; atl:sourceRecord ?src . ?d rdfs:label ?dl .
              {{ ?x atl:suitableFor <{t}> BIND(true AS ?ok) }} UNION {{ ?x atl:notSuitableFor <{t}> BIND(false AS ?ok) }}
              OPTIONAL {{ ?x atl:amenity ?am }} }} GROUP BY ?d ?dl ?x ?xl ?src ?ok"""):
            ok = r["ok"] == "true"
            if any(f["source"] == r["src"] for f in results.get(r["d"], {}).get("facts", [])):
                continue  # already counted as a matching activity
            fact = f"{r['xl']} is {'suitable' if ok else 'not suitable'} for {local(t)}"
            if r.get("amenities"):
                fact += f" (amenities: {r['amenities']})"
            _add(results, r["d"], r["dl"], 1.0 if ok else -0.5, fact, r["src"])

    all_dests = {r["d"]: (r["dl"], r["src"]) for r in sparql(f"""SELECT ?d ?dl ?src FROM <{GRAPH}> WHERE {{
        ?d a atl:Destination ; rdfs:label ?dl ; atl:sourceRecord ?src }}""")}

    vehicles = concepts.get("vehicle", [])
    if vehicles:
        # Named vehicle classes (SUV, Van), or any class that suits the travelers ("rental car" + family)
        classes = [v for v in vehicles if not v.endswith("#RentalCar")]
        if not classes:
            fit = travelers or ["http://atlas.example/ontology#Family"]
            classes = [r["vc"] for r in sparql(f"""SELECT DISTINCT ?vc FROM <{GRAPH}> WHERE {{
                ?vc a atl:VehicleClass ; atl:suitableFor ?t . VALUES ?t {{ {' '.join(f'<{t}>' for t in fit)} }} }}""")]
        values = " ".join(f"<{c}>" for c in classes)
        cars = {}
        for r in sparql(f"""SELECT ?d ?car ?cl ?src FROM <{GRAPH}> WHERE {{
              ?car atl:availableIn ?d ; atl:hasVehicleClass ?vc ; rdfs:label ?cl ; atl:sourceRecord ?src .
              VALUES ?vc {{ {values} }} }} ORDER BY ?src"""):
            cars.setdefault(r["d"], r)
        wanted = "/".join(local(c) for c in classes)
        for d, (dl, dsrc) in all_dests.items():
            if d in cars:
                _add(results, d, dl, 1.0, f"{wanted} rental available: {cars[d]['cl']}", cars[d]["src"])
            else:
                _add(results, d, dl, -1.0, f"no {wanted} rental car listed", dsrc)

    for city in concepts.get("city", []):
        months = concepts.get("month", [])
        month_filter = f"?route atl:operatesIn <{months[0]}> ." if months else ""
        routes = {}
        for r in sparql(f"""SELECT ?d ?rl ?fare ?src FROM <{GRAPH}> WHERE {{
              ?route atl:fromCity <{city}> ; atl:toDestination ?d ; rdfs:label ?rl ;
                     atl:cheapestFare ?fare ; atl:sourceRecord ?src . {month_filter} }}"""):
            if r["d"] not in routes or float(r["fare"]) < float(routes[r["d"]]["fare"]):
                routes[r["d"]] = r
        when = f" in {local(months[0])}" if months else ""
        for d, (dl, dsrc) in all_dests.items():
            if d in routes:
                fare = float(routes[d]["fare"])
                _add(results, d, dl, 1.0, f"{routes[d]['rl']}, cheapest ${fare:.0f}", routes[d]["src"])
            else:
                _add(results, d, dl, -1.0, f"no direct flights from {local(city).replace('city-', '').replace('_', ' ')}{when}", dsrc)

    ranked = sorted((r for r in results.values() if r["score"] > 0), key=lambda r: -r["score"])[:top_k]
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
        r.pop("_seen", None)
    return concepts, ranked


if __name__ == "__main__":
    request = " ".join(sys.argv[1:]) or JULIE
    concepts, ranked = graph_search(request)
    print(f"Request: {request}\n")
    print("Linked concepts:")
    for kind, uris in concepts.items():
        print(f"  {kind:9} {', '.join(local(u) for u in uris)}")
    print("\nGraph ranking:")
    for r in ranked:
        print(f"  {r['rank']}. {r['destination']:12} score {r['score']:.2f}")
        for f in r["facts"]:
            print(f"       - {f['fact']}  [{f['source']}]")
