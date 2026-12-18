"""Inject a flight delay and see what breaks, in one view.

Nothing in the graph or in SQL Server changes: the delay is a number passed to three openCypher
queries in Amazon Neptune (queries/ripple.cypher, turnaround.cypher, rebooking.cypher).

Usage:  python3 ops/inject_delay.py                 the flight seed_itineraries.py picked, 120 minutes late
        python3 ops/inject_delay.py --delay 40      try another delay
        python3 ops/inject_delay.py --flight 268578
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)
import kai_compare as kc  # noqa: E402
from disruption import MIN_CONNECTION, PARTY, assess  # noqa: E402


def saved_flight():
    """The flight seed_itineraries.py picked, from ~/.dbops_disruption (or $DISRUPTED_FLIGHT)."""
    if os.getenv("DISRUPTED_FLIGHT"):
        return int(os.environ["DISRUPTED_FLIGHT"])
    try:
        m = re.search(r"DISRUPTED_FLIGHT=(\d+)", open(os.path.expanduser("~/.dbops_disruption")).read())
        return int(m.group(1)) if m else None
    except OSError:
        return None


def hhmm(minutes):
    return f"{minutes // 60 % 24:02d}:{minutes % 60:02d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flight", type=int, default=saved_flight())
    ap.add_argument("--delay", type=int, default=120, help="minutes late (default 120)")
    a = ap.parse_args()
    if not a.flight:
        sys.exit("No flight picked yet. Run: cd /workshop/labs/hybrid_rag/ops && python3 seed_itineraries.py")

    print(kc._c("2", f"Running three graph queries in Amazon Neptune with delay={a.delay}..."))
    r = assess(a.flight, a.delay)
    if "error" in r:
        sys.exit(r["error"])
    f, bookings = r["delayed_flight"], r["bookings"]
    print()

    print(kc._section("The delay"))
    print(f"  {kc._c('1', f['number'] + ' ' + f['airline'])}  {f['origin']} → {f['dest']}  {kc._c('36', '[' + f['record'] + ']')}")
    print(f"  scheduled {f['arrives']}  +  {kc._c('1;33', str(a.delay) + ' min')}  =  lands {kc._c('1;31', r['new_arrival'])}")
    print(kc._c("2", "  Nothing in the data changes: the delay is a parameter to the queries below."))
    print()

    missed = [b for b in bookings if b["connection"] == "MISSED"]
    print(kc._section("1. Who is affected?  ripple.cypher"))
    print(kc._c("2", f"  buffer after delay = connection buffer - {a.delay}; under {MIN_CONNECTION} min, the connection is missed"))
    print(kc._c("1", f"  {'booking':<16} {'onward':<26} {'buffer':>7}  status"))
    for b in bookings:
        status = b["connection"]
        color = {"MISSED": "1;31", "ok": "32"}.get(status, "33")
        buf = "" if b["bufferAfterDelay"] is None else f"{b['bufferAfterDelay']} min"
        rec = f"{b['booking']:<16}"
        print(f"  {kc._c('36', rec)} {b['onward']:<26} {buf:>7}  {kc._c(color, status)}")
    print("  " + kc._c("1", f"{len(bookings)} bookings on the flight, {len(missed)} connections missed"))
    print()

    print(kc._section("2. What else breaks?  ripple.cypher + turnaround.cypher"))
    nights = sum(1 for b in bookings if b.get("hotel"))
    tours = sum(1 for b in bookings if b.get("tour"))
    print(f"  {kc._c('33', str(nights))} hotel nights on the arrival day and {kc._c('33', str(tours))} tours the next morning are at risk")
    for t in r["next_rotations"]:
        print(f"  {kc._c('1', t['nextRotation'])} at {t['scheduled']} probably uses the same aircraft: "
              f"{t['groundMinutes']} min on the ground, inherits " + kc._c("1;31", f"~{t['delayPassedOn']} min"))
    if not r["next_rotations"]:
        print(kc._c("2", "  No later flight inherits the delay."))
    print()

    earliest = hhmm(int(f["arrives"][:2]) * 60 + int(f["arrives"][3:5]) + a.delay + MIN_CONNECTION)
    print(kc._section("3. How do we get them there?  rebooking.cypher"))
    print(kc._c("2", f"  earliest flight out: lands {r['new_arrival']} + {MIN_CONNECTION} min = {earliest}, {PARTY} seats. Best option per destination:"))
    shown = set()
    for b in missed:
        dest = b["onward"].split(" to ", 1)[1]
        if dest in shown:
            continue
        shown.add(dest)
        opts = b.get("rebooking_options") or []
        if opts:
            o = opts[0]
            route = o["route"].split(" ", 1)[0] + (" via " + o["route"].split(" via ", 1)[1] if " via " in o["route"] else "")
            print(f"  {dest:<12} {o['stops']:<9}{route:<30} arrives {o['arrives']}, {o['seats']} seats")
        else:
            print(f"  {dest:<12} " + kc._c("31", "no flight with seats found"))
    if not missed:
        print(kc._c("32", "  No connection is missed: nobody needs rebooking."))
    print()
    print(kc._c("2", "  Try another delay: --delay 40"))


if __name__ == "__main__":
    main()
