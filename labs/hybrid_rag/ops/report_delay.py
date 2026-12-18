"""Report a flight delay to Atlas, then let Kai tell each traveler on it what the delay touches.

1. Save the delay (dbo.FlightDelays), the way the airline's feed would.
2. For every trip on that flight (dbo.Trips), gather the evidence, each with its record id:
   the flight and its new arrival, the stay's reception hours, the car desk hours, and other
   direct flights on the same route that day and the next, with seats for the party.
3. Kai (Claude on Amazon Bedrock) writes the warning and up to three ranked options, citing records.
4. The claim check verifies every citation is in the evidence, and every time Kai quotes is in it.

Usage:  python3 ops/report_delay.py --flight BA2702 --date 2027-07-10 --delay 180
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import boto3  # noqa: E402

from common import REGION, kai_sql, sql  # noqa: E402
import kai_compare as kc  # noqa: E402

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
_bedrock = boto3.client("bedrock-runtime", region_name=REGION)

SYSTEM = """You are Kai, the Atlas travel assistant. A flight on a traveler's trip is delayed. Using only the evidence:
1. "warning": say the new arrival time, then list what the delay touches (stay reception, car desk), each with how much time is left or how late it is.
2. "options": up to 3 options, best first for this party, each one sentence with what it costs them.
Keep each line short: at most 25 words before the record ids.
Every line ends with the record ids it relies on, in brackets, such as [Flights#536401] [Trips#1].
Use only times and facts from the evidence. Do not change any booking: end by asking which option the traveler wants.
Return JSON only: {"warning": [str], "options": [str], "ask": str}"""


def hhmm(t):
    return str(t)[:5]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flight", default="BA2702", help="flight number (default BA2702, Bob's flight)")
    ap.add_argument("--date", default="2027-07-10")
    ap.add_argument("--delay", type=int, default=180, help="minutes late (default 180)")
    a = ap.parse_args()

    f = sql("""SELECT FlightID, Airline, FlightNumber, OriginCity, DestCity, DepartDate, DepartTime, ArriveTime
               FROM dbo.Flights WHERE FlightNumber = %s AND DepartDate = %s""", (a.flight, a.date), database="TravelHub")
    if not f:
        sys.exit(f"No flight {a.flight} on {a.date}.")
    f = f[0]
    sched = datetime.combine(f["DepartDate"], datetime.strptime(hhmm(f["ArriveTime"]), "%H:%M").time())
    new_arrival = sched + timedelta(minutes=a.delay)
    did = sql("INSERT dbo.FlightDelays (flight_id, delay_minutes) OUTPUT inserted.delay_id VALUES (%s, %s)",
              (f["FlightID"], a.delay))[0]["delay_id"]
    print(kc._section("Delay reported"))
    print(kc._c("2", "  From: airline feed (sent by report_delay.py), saved in dbo.FlightDelays"))
    print(f"  {kc._c('1', f['FlightNumber'] + ' ' + f['OriginCity'] + ' → ' + f['DestCity'])}, {f['DepartDate']:%d %B}  "
          + kc._c("36", f"[FlightDelays#{did}]"))
    print(f"  scheduled {hhmm(f['ArriveTime'])}  +  {kc._c('1;33', str(a.delay) + ' min')}  =  lands {kc._c('1;31', f'{new_arrival:%H:%M}')}")
    print("  " + kc._c("1;33", "Kai reads the trip's records and writes a warning and options: about half a minute..."))
    print()

    # From here on Kai reads, as its own login dbops_kai_agent. The delay above is the airline feed.
    trips = kai_sql("""SELECT t.*, p.name AS stay FROM dbo.Trips t JOIN dbo.Properties p ON p.property_id = t.property_id
                   WHERE t.flight_id = %s""", (f["FlightID"],))
    if not trips:
        print("No Atlas trips on this flight.")
        return
    for t in trips:
        options = kai_sql("""SELECT FlightID, FlightNumber, DepartDate, DepartTime, ArriveTime, SeatsAvailable, Price
                         FROM dbo.Flights
                         WHERE OriginCity = %s AND DestCity = %s AND FlightID <> %s
                           AND DepartDate BETWEEN %s AND DATEADD(DAY, 1, %s) AND SeatsAvailable >= 3
                         ORDER BY DepartDate, DepartTime""",
                      (f["OriginCity"], f["DestCity"], f["FlightID"], a.date, a.date), database="TravelHub")
        ev = {
            f"Flights#{f['FlightID']}": {"flight": f"{f['Airline']} {f['FlightNumber']}", "date": str(f["DepartDate"]),
                                         "departs": hhmm(f["DepartTime"]), "arrives_scheduled": hhmm(f["ArriveTime"])},
            f"FlightDelays#{did}": {"delay_minutes": a.delay, "new_arrival": f"{new_arrival:%H:%M}"},
            f"Trips#{t['trip_id']}": {"traveler": t["traveler"], "party": t["party"], "check_in": str(t["check_in"]),
                                      "nights": t["nights"], "car_desk": t["car_desk"],
                                      "car_desk_closes": hhmm(t["car_desk_closes"]),
                                      "car_hold_until_if_told": hhmm(t["car_hold_until"]),
                                      "reception_closes": hhmm(t["reception_closes"])},
            f"Properties#{t['property_id']}": {"stay": t["stay"]},
        }
        for o in options:
            ev[f"Flights#{o['FlightID']}"] = {"flight": o["FlightNumber"], "date": str(o["DepartDate"]), "departs": hhmm(o["DepartTime"]),
                                              "arrives": hhmm(o["ArriveTime"]), "seats_left": o["SeatsAvailable"],
                                              "fare_usd": float(o["Price"])}
        r = _bedrock.converse(modelId=MODEL_ID, system=[{"text": SYSTEM}], inferenceConfig={"maxTokens": 1500},
                              messages=[{"role": "user", "content": [{"text": json.dumps({"evidence": ev})}]}])
        ans = json.loads(re.search(r"\{.*\}", "".join(b.get("text", "") for b in r["output"]["message"]["content"]), re.S).group(0))

        def show(line, first, rest):
            n = len(re.findall(r"\[([A-Za-z]+#\d+)\]", line))
            text = re.sub(r"\s*\[[A-Za-z]+#\d+\]", "", line).strip() + kc._c("2", f"  · {n} record{'s' if n != 1 else ''}")
            for w in kc._wrap(text, first, rest):
                print(w)

        print(kc._section(f"Kai warns {t['traveler']}"))
        for line in ans["warning"]:
            show(line, "  " + kc._c("31", "!") + " ", "    ")
        print()
        print(kc._section("Options, best first"))
        for i, line in enumerate(ans["options"], 1):
            show(line, "  " + kc._c("1", f"{i}.") + " ", "     ")
        print()
        for w in kc._wrap(re.sub(r"\s*\[[A-Za-z]+#\d+\]", "", ans["ask"]), "  " + kc._c("1", "Kai: "), "       "):
            print(w)
        print()

        # Claim check: every cited record is in the evidence; every time quoted is in the cited records
        lines = ans["warning"] + ans["options"]
        cites = [c for line in lines for c in re.findall(r"\[([A-Za-z]+#\d+)\]", line)]
        problems = [f"{c} is not in the evidence" for c in cites if c not in ev]
        for line in lines:
            cited = " ".join(json.dumps(ev.get(c, {})) for c in re.findall(r"\[([A-Za-z]+#\d+)\]", line))
            for tm in re.findall(r"\b\d{1,2}:\d{2}\b", line):
                if tm.zfill(5) not in cited:
                    problems.append(f"{tm} is not in the records cited by: {line[:60]}...")
        print(kc._section("Claim check"))
        if not problems:
            print("  " + kc._c("1;32", f"PASSED: all {len(cites)} citations match their records"))
        else:
            print("  " + kc._c("1;31", f"FAILED: {len(problems)} problems in {len(cites)} citations"))
        for p in problems:
            print(kc._c("31", f"  - {p}"))


if __name__ == "__main__":
    main()
