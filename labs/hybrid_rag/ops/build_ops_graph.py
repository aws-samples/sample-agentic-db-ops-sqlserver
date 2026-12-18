"""Load the operations graph (openCypher property graph) into Amazon Neptune.

Reads TravelHub (SQL Server) and creates:
  (:Flight)   flights on the disruption day and the day after, with seats left
  (:City)     origin and destination cities
  (:Booking)  seeded itineraries (seed_itineraries.py), with (:Hotel) and (:Tour)
Edges:
  (:Booking)-[:HAS_FLIGHT {leg}]->(:Flight)
  (:Booking)-[:STAYS_AT {checkIn}]->(:Hotel)      (:Booking)-[:BOOKED_TOUR {date}]->(:Tour)
  (:Flight)-[:DEPARTS_FROM]->(:City)              (:Flight)-[:ARRIVES_AT]->(:City)
  (:Flight)-[:CONNECTS_TO {bufferMinutes}]->(:Flight)          legs booked together
  (:Flight)-[:POTENTIAL_TURNAROUND {groundMinutes}]->(:Flight) same airline, 45-90 min on the ground

Times are stored as minutes since 00:00 on the disruption day, so a delay is plain addition.
Each node keeps a `record` such as Flights#268578, so every fact can be cited.

Usage:  python3 build_ops_graph.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common import opencypher, sql  # noqa: E402
import kai_compare as kc  # noqa: E402

DAY = "2027-07-10"
SENTINEL = "2027-06-15 10:10:10"
LABELS = ["Flight", "City", "Booking", "Hotel", "Tour"]


def hub(q, **kw):
    return sql(q, kw.get("params"), database="TravelHub")


def batched(rows, query, size=400):
    for i in range(0, len(rows), size):
        opencypher(query, rows=rows[i:i + size])


def main():
    print(kc._section('Build the operations graph in Amazon Neptune'))
    for label in LABELS:
        # Leave the tiny starter graph (label Starter) alone
        opencypher(f"MATCH (n:{label}) WHERE NOT n:Starter DETACH DELETE n")
    print("  " + kc._c("32", "✓") + " " + "Cleared the previous operations graph")

    flights = hub(f"""
        SELECT f.FlightID AS id, f.FlightNumber AS number, f.Airline AS airline, f.OriginCity AS origin, f.DestCity AS dest,
               DATEDIFF(DAY, '{DAY}', f.DepartDate) * 1440 + DATEDIFF(MINUTE, '00:00', f.DepartTime) AS depart,
               DATEDIFF(DAY, '{DAY}', f.DepartDate) * 1440 + DATEDIFF(MINUTE, '00:00', f.ArriveTime)
                 + CASE WHEN f.ArriveTime < f.DepartTime THEN 1440 ELSE 0 END AS arrive,
               CONVERT(VARCHAR(10), f.DepartDate, 23) AS date, CONVERT(VARCHAR(5), f.DepartTime, 108) AS departTime,
               CONVERT(VARCHAR(5), f.ArriveTime, 108) AS arriveTime,
               COALESCE(i.TotalUnits - i.BookedUnits, f.SeatsAvailable) AS seatsLeft
        FROM dbo.Flights f
        LEFT JOIN dbo.AvailabilityInventory i ON i.ItemType = 'Flight' AND i.ItemID = f.FlightID AND i.AvailableDate = f.DepartDate
        WHERE f.DepartDate BETWEEN '{DAY}' AND DATEADD(DAY, 1, '{DAY}')
          AND LEN(f.OriginCity) > 3 AND LEN(f.DestCity) > 3 AND f.OriginCity <> f.DestCity""")
    for f in flights:
        f["key"] = f"flight-{f['id']}"
        f["record"] = f"Flights#{f['id']}"
    cities = sorted({f["origin"] for f in flights} | {f["dest"] for f in flights})
    batched([{"key": f"city-{c}", "name": c} for c in cities], "UNWIND $rows AS r CREATE (:City {`~id`: r.key, name: r.name})")
    batched(flights, """UNWIND $rows AS r
        CREATE (:Flight {`~id`: r.key, id: r.id, record: r.record, number: r.number, airline: r.airline,
                         origin: r.origin, dest: r.dest, date: r.date, departTime: r.departTime, arriveTime: r.arriveTime,
                         depart: r.depart, arrive: r.arrive, seatsLeft: r.seatsLeft})""")
    batched(flights, """UNWIND $rows AS r
        MATCH (f) WHERE id(f) = r.key MATCH (o) WHERE id(o) = 'city-' + r.origin MATCH (d) WHERE id(d) = 'city-' + r.dest
        CREATE (f)-[:DEPARTS_FROM]->(o), (f)-[:ARRIVES_AT]->(d)""")
    print("  " + kc._c("32", "✓") + " " + f"{len(flights)} flights and {len(cities)} cities")

    bookings = hub(f"SELECT BookingID AS id, UserID AS userId FROM dbo.Bookings WHERE BookingDate = '{SENTINEL}'")
    ids = ",".join(str(b["id"]) for b in bookings) or "0"
    batched([{"key": f"booking-{b['id']}", "id": b["id"], "record": f"Bookings#{b['id']}", "userId": b["userId"]} for b in bookings],
            "UNWIND $rows AS r CREATE (:Booking {`~id`: r.key, id: r.id, record: r.record, userId: r.userId})")
    legs = hub(f"""SELECT bf.BookingID AS b, bf.FlightID AS f,
                          ROW_NUMBER() OVER (PARTITION BY bf.BookingID ORDER BY fl.DepartDate, fl.DepartTime) AS leg
                   FROM dbo.BookingFlights bf JOIN dbo.Flights fl ON fl.FlightID = bf.FlightID WHERE bf.BookingID IN ({ids})""")
    batched([{"b": f"booking-{l['b']}", "f": f"flight-{l['f']}", "leg": l["leg"]} for l in legs],
            "UNWIND $rows AS r MATCH (b) WHERE id(b) = r.b MATCH (f) WHERE id(f) = r.f CREATE (b)-[:HAS_FLIGHT {leg: r.leg}]->(f)")
    hotels = hub(f"""SELECT bh.BookingID AS b, h.HotelID AS id, h.HotelName AS name, h.City AS city,
                            CONVERT(VARCHAR(10), bh.CheckInDate, 23) AS checkIn
                     FROM dbo.BookingHotels bh JOIN dbo.Hotels h ON h.HotelID = bh.HotelID WHERE bh.BookingID IN ({ids})""")
    batched([dict(h, key=f"hotel-{h['id']}", record=f"Hotels#{h['id']}") for h in {h["id"]: h for h in hotels}.values()],
            "UNWIND $rows AS r CREATE (:Hotel {`~id`: r.key, id: r.id, record: r.record, name: r.name, city: r.city})")
    batched([{"b": f"booking-{h['b']}", "h": f"hotel-{h['id']}", "checkIn": h["checkIn"]} for h in hotels],
            "UNWIND $rows AS r MATCH (b) WHERE id(b) = r.b MATCH (h) WHERE id(h) = r.h CREATE (b)-[:STAYS_AT {checkIn: r.checkIn}]->(h)")
    tours = hub(f"""SELECT ba.BookingID AS b, a.ActivityID AS id, a.ActivityName AS name, a.City AS city,
                           CONVERT(VARCHAR(10), ba.ActivityDate, 23) AS date
                    FROM dbo.BookingActivities ba JOIN dbo.Activities a ON a.ActivityID = ba.ActivityID WHERE ba.BookingID IN ({ids})""")
    batched([dict(t, key=f"tour-{t['id']}", record=f"TravelHub.Activities#{t['id']}") for t in {t["id"]: t for t in tours}.values()],
            "UNWIND $rows AS r CREATE (:Tour {`~id`: r.key, id: r.id, record: r.record, name: r.name, city: r.city})")
    batched([{"b": f"booking-{t['b']}", "t": f"tour-{t['id']}", "date": t["date"]} for t in tours],
            "UNWIND $rows AS r MATCH (b) WHERE id(b) = r.b MATCH (t) WHERE id(t) = r.t CREATE (b)-[:BOOKED_TOUR {date: r.date}]->(t)")
    print("  " + kc._c("32", "✓") + " " + f"{len(bookings)} bookings, {len(legs)} flight legs, {len(hotels)} hotel stays, {len(tours)} tours")

    # Inferred edges: legs booked together, and same-airline turnarounds at the same city
    by_id = {f["id"]: f for f in flights}
    per_booking = {}
    for l in sorted(legs, key=lambda l: (l["b"], l["leg"])):
        per_booking.setdefault(l["b"], []).append(l["f"])
    connects = {}
    for fl in per_booking.values():
        for a, b in zip(fl, fl[1:]):
            if a in by_id and b in by_id:
                connects[(a, b)] = by_id[b]["depart"] - by_id[a]["arrive"]
    batched([{"a": f"flight-{a}", "b": f"flight-{b}", "buffer": m} for (a, b), m in connects.items()],
            "UNWIND $rows AS r MATCH (a) WHERE id(a) = r.a MATCH (b) WHERE id(b) = r.b CREATE (a)-[:CONNECTS_TO {bufferMinutes: r.buffer}]->(b)")
    turn = []
    arrivals = {}
    for f in flights:
        arrivals.setdefault((f["airline"], f["dest"]), []).append(f)
    for b in flights:
        for a in arrivals.get((b["airline"], b["origin"]), []):
            gap = b["depart"] - a["arrive"]
            if 45 <= gap <= 90 and a["id"] != b["id"]:
                turn.append({"a": a["key"], "b": b["key"], "gap": gap})
    batched(turn, "UNWIND $rows AS r MATCH (a) WHERE id(a) = r.a MATCH (b) WHERE id(b) = r.b CREATE (a)-[:POTENTIAL_TURNAROUND {groundMinutes: r.gap}]->(b)")
    print("  " + kc._c("32", "✓") + " " + f"{len(connects)} CONNECTS_TO edges, {len(turn)} POTENTIAL_TURNAROUND edges")


if __name__ == "__main__":
    main()
