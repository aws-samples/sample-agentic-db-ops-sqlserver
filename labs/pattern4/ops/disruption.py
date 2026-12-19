"""Assess a flight delay with the operations graph (openCypher in Amazon Neptune).

assess(flight_id, delay) returns, with a record ID on every fact:
  - every booking on the delayed flight, its onward connection, and whether it is missed
  - the hotel night and tour each booking holds at its destination
  - the next same-airline rotation that may inherit the delay (inferred turnaround)
  - the earliest rebooking options with seats for each missed connection

Usage:  python3 disruption.py 268578 120
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common import opencypher  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
QUERIES = os.path.join(HERE, "..", "queries")
MIN_CONNECTION = 45
PARTY = 2


def _query(name):
    return open(os.path.join(QUERIES, name)).read()


def assess(flight_id, delay, options_per_booking=2):
    flight = opencypher("MATCH (f:Flight {id: $id}) RETURN f.record AS record, f.number AS number, f.airline AS airline, "
                        "f.origin AS origin, f.dest AS dest, f.departTime AS departs, f.arriveTime AS arrives, f.arrive AS arrive",
                        id=flight_id)
    if not flight:
        return {"error": f"Flight {flight_id} is not in the operations graph (10-11 July 2027)."}
    flight = flight[0]
    bookings = opencypher(_query("ripple.cypher"), flight=flight_id, delay=delay)
    rotations = opencypher(_query("turnaround.cypher"), flight=flight_id, delay=delay)
    earliest = flight["arrive"] + delay + MIN_CONNECTION
    rebooking_cache = {}
    for b in bookings:
        if b["connection"] != "MISSED":
            continue
        dest = b["onward"].split(" to ", 1)[1]
        if dest not in rebooking_cache:
            rows = opencypher(_query("rebooking.cypher"), **{"from": flight["dest"], "to": dest, "earliest": earliest, "party": PARTY})
            rows.sort(key=lambda r: r["arriveMinutes"])
            rebooking_cache[dest] = [{k: v for k, v in r.items() if k != "arriveMinutes"} for r in rows[:options_per_booking]]
        b["rebooking_options"] = rebooking_cache[dest]
    return {
        "delayed_flight": {k: v for k, v in flight.items() if k != "arrive"},
        "delay_minutes": delay,
        "new_arrival": f"{(flight['arrive'] + delay) // 60 % 24:02d}:{(flight['arrive'] + delay) % 60:02d}",
        "minimum_connection_minutes": MIN_CONNECTION,
        "bookings": bookings,
        "next_rotations": rotations,
    }


if __name__ == "__main__":
    flight_id, delay = int(sys.argv[1]), int(sys.argv[2])
    r = assess(flight_id, delay)
    if "error" in r:
        sys.exit(r["error"])
    f = r["delayed_flight"]
    print(f"{f['number']} {f['airline']} {f['origin']} -> {f['dest']} [{f['record']}], {delay} minutes late: lands {r['new_arrival']} instead of {f['arrives']}\n")
    missed = [b for b in r["bookings"] if b["connection"] == "MISSED"]
    print(f"Bookings on the flight: {len(r['bookings'])}, connections missed: {len(missed)}")
    for b in r["bookings"]:
        print(f"  {b['booking']:16} {b['onward']:26} {b['connection']:12} hotel: {b['hotel']}")
        print(f"  {'':16} tour: {b['tour']}")
        for o in b.get("rebooking_options", []):
            print(f"  {'':16}   rebook: {o['route']} -> arrives {o['arrives']}, {o['seats']} seats [{o['records']}]")
    for t in r["next_rotations"]:
        print(f"\nKnock-on: {t['nextRotation']} at {t['scheduled']} [{t['flight']}] has {t['groundMinutes']} minutes on the ground "
              f"and inherits about {t['delayPassedOn']} minutes of delay ({t['bookingsOnIt']} seeded bookings on it)")
