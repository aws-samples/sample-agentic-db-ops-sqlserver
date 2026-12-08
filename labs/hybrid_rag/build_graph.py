"""Build the travel knowledge graph in Amazon Neptune from the TravelAI database.

1. Parse the ontology (ontology/atlas-travel.ttl) with rdflib, which also validates it.
2. Read destinations, activities and stays from SQL Server and turn each row into
   graph nodes, classified by the rules below.
3. Replace the named graph in Neptune with ontology + instances (SPARQL INSERT DATA).

Usage:  python3 build_graph.py
"""
import json
import os
import re

from rdflib import Graph, Literal, Namespace, RDF, RDFS, URIRef

from common import GRAPH, sparql, sparql_update, sql, local

ATL = Namespace("http://atlas.example/ontology#")
ID = Namespace("http://atlas.example/id/")
HERE = os.path.dirname(os.path.abspath(__file__))

SOUTHERN = {"NZ", "ZA", "PE", "AU", "AR", "CL"}
DRY_SEASON = {"ID": "DrySeasonIndonesia", "PE": "DrySeasonAndes", "TZ": "DrySeasonEastAfrica"}

# Activity classification: first matching rule wins. Each rule is (class, words in the
# activity name or tags). Category is the fallback.
ACTIVITY_RULES = [
    ("Surfing", ["surf"]),
    ("Paddling", ["canoe", "kayak", "paddle"]),
    ("BoatTrip", ["sail", "cruise", "boat"]),
    ("SnowActivity", ["ski", "snow", "ice walk"]),
    ("Adrenaline", ["bungy", "adrenaline"]),
    ("Wildlife", ["wildlife", "game drive", "penguin", "monkey"]),
    ("Hiking", ["hike", "trail", "trek"]),
    ("Wellness", ["yoga", "wellness"]),
]
CATEGORY_CLASS = {"culture": "CultureActivity", "food": "FoodActivity", "nature": "Sightseeing", "adventure": "OutdoorActivity"}

# Destination features come from words in the destination description.
FEATURE_WORDS = {
    "Coast": r"\b(beach|beaches|coast|coastal|island|seaside|ocean|bay|harbour|harbor)\b",
    "Mountains": r"\b(mountain|mountains|alpine|peaks|glacier|volcanic)\b",
    "Historic": r"\b(ancient|historic|medieval|imperial|temple|temples|roman|old town)\b",
}


def season_for(country, best_season):
    if best_season == "dry season":
        return DRY_SEASON.get(country)
    if country == "TH" and best_season == "winter":
        return "TropicalDryWinter"
    hemi = "Southern" if country in SOUTHERN else "Northern"
    return f"{hemi}{best_season.capitalize()}"


def build_instances(g):
    stats = {"destinations": 0, "activities": 0, "stays": 0}
    for d in sql("SELECT destination_id, name, country_code, best_season, CAST(description AS NVARCHAR(MAX)) AS description FROM Destinations"):
        node = ID[f"dest-{d['destination_id']}"]
        g.add((node, RDF.type, ATL.Destination))
        g.add((node, RDFS.label, Literal(d["name"])))
        g.add((node, ATL.sourceRecord, Literal(f"Destinations#{d['destination_id']}")))
        g.add((node, ATL.inHemisphere, Literal("Southern" if d["country_code"] in SOUTHERN else "Northern")))
        season = season_for(d["country_code"], d["best_season"])
        if season:
            g.add((node, ATL.goodIn, ATL[season]))
        for feature, pattern in FEATURE_WORDS.items():
            if re.search(pattern, d["description"] or "", re.I):
                g.add((node, ATL.hasFeature, ATL[feature]))
        stats["destinations"] += 1

    for a in sql("SELECT activity_id, destination_id, name, category, difficulty, CAST(tags AS NVARCHAR(400)) AS tags FROM Activities WHERE is_active = 1"):
        node = ID[f"act-{a['activity_id']}"]
        tags = json.loads(a["tags"] or "[]")
        text = (a["name"] + " " + " ".join(tags)).lower()
        cls = next((c for c, words in ACTIVITY_RULES if any(w in text for w in words)), None)
        cls = cls or ("WaterActivity" if "water" in tags else CATEGORY_CLASS.get(a["category"], "Activity"))
        dest = ID[f"dest-{a['destination_id']}"]
        g.add((node, RDF.type, ATL[cls]))
        g.add((node, RDFS.label, Literal(a["name"])))
        g.add((node, ATL.sourceRecord, Literal(f"Activities#{a['activity_id']}")))
        g.add((node, ATL.inDestination, dest))
        g.add((dest, ATL.offersActivity, node))
        if "family-friendly" in tags:
            g.add((node, ATL.suitableFor, ATL.Family))
        if "romantic" in tags:
            g.add((node, ATL.suitableFor, ATL.Couple))
        if a["difficulty"] == "hard" or cls == "Adrenaline":
            g.add((node, ATL.notSuitableFor, ATL.Family))
        stats["activities"] += 1

    for s in sql("SELECT property_id, destination_id, name, property_type, CAST(amenities AS NVARCHAR(400)) AS amenities FROM Properties WHERE is_active = 1"):
        node = ID[f"stay-{s['property_id']}"]
        amenities = {k for k, v in json.loads(s["amenities"] or "{}").items() if v in (True, 1)}
        dest = ID[f"dest-{s['destination_id']}"]
        g.add((node, RDF.type, ATL.Stay))
        g.add((node, RDFS.label, Literal(s["name"])))
        g.add((node, ATL.sourceRecord, Literal(f"Properties#{s['property_id']}")))
        g.add((node, ATL.inDestination, dest))
        g.add((dest, ATL.hasStay, node))
        for amenity in sorted(amenities):
            g.add((node, ATL.amenity, Literal(amenity)))
        if amenities & {"kids_club", "family_suites", "family_rooms"}:
            g.add((node, ATL.suitableFor, ATL.Family))
        if "adults_only" in amenities:
            g.add((node, ATL.notSuitableFor, ATL.Family))
            g.add((node, ATL.suitableFor, ATL.Couple))
        if "beachfront" in amenities:
            g.add((node, ATL.hasFeature, ATL.Coast))
        stats["stays"] += 1
    names = {d["name"]: d["destination_id"] for d in sql("SELECT destination_id, name FROM Destinations")}

    # Rental cars (TravelHub.Cars), linked to destinations by city name
    for c in sql("SELECT CarID, City, Company, CarType, Model, Seats FROM dbo.Cars WHERE Available = 1", database="TravelHub"):
        if c["City"] not in names:
            continue
        node = ID[f"car-{c['CarID']}"]
        g.add((node, RDF.type, ATL.RentalCar))
        g.add((node, RDFS.label, Literal(f"{c['Company']} {c['Model']} ({c['CarType']})")))
        g.add((node, ATL.hasVehicleClass, ATL[c["CarType"]]))
        g.add((node, ATL.seats, Literal(int(c["Seats"]))))
        g.add((node, ATL.availableIn, ID[f"dest-{names[c['City']]}"]))
        g.add((node, ATL.sourceRecord, Literal(f"Cars#{c['CarID']}")))
        stats["cars"] = stats.get("cars", 0) + 1

    # Direct flight routes (TravelHub.Flights): one node per origin city, destination and month,
    # citing the cheapest flight of that month
    months = ["January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"]
    rows = sql("""
        WITH f AS (
            SELECT FlightID, OriginCity, DestCity, MONTH(DepartDate) AS m, Price,
                   COUNT(*) OVER (PARTITION BY OriginCity, DestCity, MONTH(DepartDate)) AS flights,
                   ROW_NUMBER() OVER (PARTITION BY OriginCity, DestCity, MONTH(DepartDate) ORDER BY Price, FlightID) AS rn
            FROM dbo.Flights WHERE LEN(OriginCity) > 3)
        SELECT FlightID, OriginCity, DestCity, m, Price, flights FROM f WHERE rn = 1""", database="TravelHub")
    for r in rows:
        if r["DestCity"] not in names or r["OriginCity"] == r["DestCity"]:
            continue
        city = ID["city-" + r["OriginCity"].replace(" ", "_")]
        g.add((city, RDF.type, ATL.City))
        g.add((city, RDFS.label, Literal(r["OriginCity"])))
        node = ID[f"route-{r['OriginCity'].replace(' ', '_')}-{names[r['DestCity']]}-{r['m']}"]
        g.add((node, RDF.type, ATL.FlightRoute))
        g.add((node, RDFS.label, Literal(f"{r['OriginCity']} to {r['DestCity']} in {months[r['m'] - 1]}: {r['flights']} direct flights")))
        g.add((node, ATL.fromCity, city))
        g.add((node, ATL.toDestination, ID[f"dest-{names[r['DestCity']]}"]))
        g.add((node, ATL.operatesIn, ATL[months[r["m"] - 1]]))
        g.add((node, ATL.cheapestFare, Literal(float(r["Price"]))))
        g.add((node, ATL.sourceRecord, Literal(f"Flights#{r['FlightID']}")))
        stats["routes"] = stats.get("routes", 0) + 1
    return stats


def load(g, batch=400):
    sparql_update(f"DROP SILENT GRAPH <{GRAPH}>")
    lines = [l for l in g.serialize(format="nt").splitlines() if l.strip()]
    for i in range(0, len(lines), batch):
        sparql_update(f"INSERT DATA {{ GRAPH <{GRAPH}> {{\n" + "\n".join(lines[i:i + batch]) + "\n} }")
    return len(lines)


def main():
    g = Graph()
    g.parse(os.path.join(HERE, "ontology", "atlas-travel.ttl"), format="turtle")
    print(f"1. Ontology parsed: {len(g)} triples")
    stats = build_instances(g)
    print(f"2. From TravelAI: {stats['destinations']} destinations, {stats['activities']} activities, {stats['stays']} stays")
    print(f"   From TravelHub: {stats.get('cars', 0)} rental cars, {stats.get('routes', 0)} flight routes (origin, destination, month)")
    total = load(g)
    print(f"3. Loaded {total} triples into Neptune graph <{GRAPH}>")
    rows = sparql(f"""SELECT ?class (COUNT(?x) AS ?n) FROM <{GRAPH}>
                      WHERE {{ ?x a ?class . ?class rdfs:subClassOf* atl:Activity }} GROUP BY ?class ORDER BY DESC(?n)""")
    print("   Activities by class: " + ", ".join(f"{local(r['class'])} {r['n']}" for r in rows))


if __name__ == "__main__":
    main()
