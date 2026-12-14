"""The one graph query the Atlas graph route runs. Shared by the Lambda and by graph_search.py.

Input: flight_from (city), month (1-12), near (words such as "dog-friendly beach cafe").
Output rows, best first: destination_id, name, rank, direct_flights, flight_record, near, walk_m, place_record.
"""
import re

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
NEAR_CLASS = [("beach bar", "BeachBar"), ("chiringuito", "BeachBar"), ("beach cafe", "BeachCafe"),
              ("cafe", "BeachCafe"), ("taverna", "Taverna")]
GRAPH = "http://atlas.example/graph/travel"


def build(flight_from, month, near=""):
    city = re.sub(r"[^A-Za-z .'-]", "", flight_from or "")[:40]
    m = MONTHS[int(month) - 1]
    near = (near or "").lower()
    cls = next((c for w, c in NEAR_CLASS if w in near), None)
    place = ""
    if cls:
        dog = "?place atl:dogFriendly true ." if "dog" in near else ""
        place = f"""OPTIONAL {{ ?dest atl:hasStay ?stay . ?stay atl:nearPlace ?place .
                    ?place a ?pc ; rdfs:label ?placeLabel ; atl:sourceRecord ?placeRec ; atl:walkMeters ?meters .
                    ?pc rdfs:subClassOf* atl:{cls} ; rdfs:label ?placeClass . {dog} }}"""
    return f"""PREFIX atl: <http://atlas.example/ontology#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?destRec ?destLabel ?routeLabel ?routeRec ?placeLabel ?placeClass ?placeRec ?meters FROM <{GRAPH}> WHERE {{
  ?route a atl:FlightRoute ; atl:fromCity/rdfs:label "{city}" ; atl:operatesIn atl:{m} ;
         atl:toDestination ?dest ; rdfs:label ?routeLabel ; atl:sourceRecord ?routeRec .
  ?dest rdfs:label ?destLabel ; atl:sourceRecord ?destRec .
  {place}
}}"""


def rank(bindings):
    """One row per destination with a direct flight. Only destinations near a matching place get a
    rank (best: the shortest walk); the others have rank None: they pass the flight rule, nothing more."""
    v = lambda b, k: b.get(k, {}).get("value")
    by = {}
    for b in bindings:
        d = by.setdefault(v(b, "destRec"), {"name": v(b, "destLabel"), "flights": int(re.search(r": (\d+) direct", v(b, "routeLabel")).group(1)),
                                             "flight_record": v(b, "routeRec"), "near": None, "meters": None, "place_record": None})
        if v(b, "placeRec") and (d["meters"] is None or int(v(b, "meters")) < d["meters"]):
            d.update(near=f"{v(b, 'placeLabel')} ({v(b, 'placeClass')})", meters=int(v(b, "meters")), place_record=v(b, "placeRec"))
    rows = sorted(by.items(), key=lambda kv: (kv[1]["meters"] is None, kv[1]["meters"] or 0, kv[1]["name"]))
    out, n = [], 0
    for rec, d in rows:
        n += 1 if d["near"] else 0
        out.append({"destination_id": int(rec.split("#")[1]), "name": d["name"], "rank": n if d["near"] else None,
                    "direct_flights": d["flights"], "flight_record": d["flight_record"],
                    "near": d["near"], "walk_m": d["meters"], "place_record": d["place_record"]})
    return out
