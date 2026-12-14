"""Build the Pattern 4b graphs in Amazon Neptune.

  --graph travel      RDF travel graph: destinations, activities, stays, cars, direct flight
                      routes (Pattern 4), plus the places near each stay (dbo.Places), classified
                      by ontology/places.ttl: a chiringuito is a BeachBar, and a BeachBar is a BeachCafe.
  --graph operations  openCypher operations graph: flights, connections, bookings (Pattern 4).

Usage:  python3 load_graph.py --graph travel
        python3 load_graph.py --graph operations
"""
import argparse
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
P4 = HERE
sys.path.insert(0, P4)

from rdflib import Graph, Literal, Namespace, RDF, RDFS, XSD  # noqa: E402

import build_graph as p4  # noqa: E402
from common import GRAPH, sparql, sql  # noqa: E402

ATL = Namespace("http://atlas.example/ontology#")
ID = Namespace("http://atlas.example/id/")
PLACE_CLASS = {"chiringuito": "BeachBar", "xiringuito": "BeachBar", "beach bar": "BeachBar",
               "beach cafe": "BeachCafe", "taverna": "Taverna"}


def add_places(g):
    n = 0
    for p in sql("SELECT place_id, property_id, name, place_type, dog_friendly, meters FROM dbo.Places"):
        node = ID[f"place-{p['place_id']}"]
        g.add((node, RDF.type, ATL[PLACE_CLASS.get(p["place_type"].lower(), "EatingPlace")]))
        g.add((node, RDFS.label, Literal(p["name"])))
        g.add((node, ATL.dogFriendly, Literal(bool(p["dog_friendly"]))))
        g.add((node, ATL.walkMeters, Literal(int(p["meters"]), datatype=XSD.integer)))
        g.add((node, ATL.sourceRecord, Literal(f"Places#{p['place_id']}")))
        g.add((ID[f"stay-{p['property_id']}"], ATL.nearPlace, node))
        n += 1
    return n


def travel():
    g = Graph()
    g.parse(os.path.join(P4, "ontology", "atlas-travel.ttl"), format="turtle")
    g.parse(os.path.join(HERE, "ontology", "places.ttl"), format="turtle")
    print(f"1. Ontology parsed: {len(g)} triples (atlas-travel.ttl + places.ttl)")
    s = p4.build_instances(g)
    places = add_places(g)
    print(f"2. From TravelAI: {s['destinations']} destinations, {s['activities']} activities, "
          f"{s['stays']} stays, {places} places")
    print(f"   From TravelHub: {s.get('cars', 0)} rental cars, {s.get('routes', 0)} flight routes (origin, destination, month)")
    print(f"3. Loaded {p4.load(g)} triples into Neptune graph <{GRAPH}>")
    rows = sparql(f"""SELECT ?label ?cls FROM <{GRAPH}> WHERE {{
                        ?p a ?c ; rdfs:label ?label . ?c rdfs:subClassOf* atl:BeachCafe ; rdfs:label ?cls }}""")
    print("   Beach cafes, by class: " + ", ".join(f"{r['label']} ({r['cls']})" for r in rows))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", choices=["travel", "operations"], required=True)
    a = ap.parse_args()
    if a.graph == "travel":
        travel()
    else:
        sys.argv = [os.path.join(P4, "ops", "build_ops_graph.py")]
        runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
