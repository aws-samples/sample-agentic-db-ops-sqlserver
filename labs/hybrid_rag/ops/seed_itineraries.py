"""Seed multi-leg itineraries in TravelHub for the disruption use case.

The TravelHub schema already links bookings to flights, hotels and activities
(BookingFlights, BookingHotels, BookingActivities), but the lab dataset ships those
link tables empty. This script fills them with itineraries built from real
same-day connections in the Flights table. It inserts rows only; it does not
change any table or column.

Seeded bookings carry BookingDate = 2027-06-15 10:10:10 so the script can remove
and recreate them on every run.

Usage:  python3 seed_itineraries.py            # seed (replaces an earlier seed)
        python3 seed_itineraries.py --remove   # remove the seeded rows only
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import json  # noqa: E402

import boto3  # noqa: E402
import pymssql  # noqa: E402

from common import DB_SECRET_ID, REGION  # noqa: E402
import kai_compare as kc  # noqa: E402

DAY = "2027-07-10"
SENTINEL = "2027-06-15 10:10:10"
BACKGROUND = 300          # other two-leg itineraries on the same day
SCENARIO_CONNECTIONS = 8  # bookings that connect from the disrupted flight
DELAY_MINUTES = 120       # the delay the lab applies
MIN_CONNECT = 45          # minimum connection time

CONNECTIONS = f"""
    SELECT a.FlightID AS a_id, b.FlightID AS b_id, a.DestCity AS hub, b.DestCity AS final_city,
           DATEDIFF(MINUTE, a.ArriveTime, b.DepartTime) AS buffer_min
    FROM dbo.Flights a JOIN dbo.Flights b
      ON b.OriginCity = a.DestCity AND b.DepartDate = a.DepartDate AND b.DestCity <> a.OriginCity
     AND DATEDIFF(MINUTE, a.ArriveTime, b.DepartTime) BETWEEN 45 AND 180
    WHERE a.DepartDate = '{DAY}' AND a.ArriveTime > a.DepartTime
      AND LEN(a.OriginCity) > 3 AND LEN(a.DestCity) > 3 AND LEN(b.DestCity) > 3
"""


def connect():
    s = json.loads(boto3.client("secretsmanager", region_name=REGION).get_secret_value(SecretId=DB_SECRET_ID)["SecretString"])
    return pymssql.connect(server=s["host"], user=s["username"], password=s["password"], port=int(s["port"]),
                           database="TravelHub", login_timeout=15, timeout=300)


def main():
    print(kc._section('Seed package trips in TravelHub'))
    conn = connect()
    cur = conn.cursor(as_dict=True)

    # 1. Remove an earlier seed
    cur.execute(f"SELECT BookingID FROM dbo.Bookings WHERE BookingDate = '{SENTINEL}'")
    old = [r["BookingID"] for r in cur.fetchall()]
    if old:
        ids = ",".join(map(str, old))
        for t in ("BookingFlights", "BookingHotels", "BookingActivities"):
            cur.execute(f"DELETE FROM dbo.{t} WHERE BookingID IN ({ids})")
        cur.execute(f"DELETE FROM dbo.Bookings WHERE BookingID IN ({ids})")
    print("  " + kc._c("32", "✓") + " " + f"Removed {len(old)} previously seeded bookings")
    if "--remove" in sys.argv:
        conn.commit()
        conn.close()
        return

    # 2. The disrupted flight: the inbound flight on DAY with the most onward connections,
    #    preferring one whose airline leaves the same city 45-90 minutes after it lands, so
    #    the knock-on (turnaround) query in 4.3 has a flight to find.
    cur.execute(f"""WITH c AS ({CONNECTIONS}),
        t AS (SELECT DISTINCT a.FlightID AS a_id FROM dbo.Flights a JOIN dbo.Flights g
                ON g.Airline = a.Airline AND g.OriginCity = a.DestCity AND g.DepartDate = a.DepartDate
               AND g.FlightID <> a.FlightID AND DATEDIFF(MINUTE, a.ArriveTime, g.DepartTime) BETWEEN 45 AND 90
              WHERE a.DepartDate = '{DAY}')
        SELECT TOP 1 c.a_id, c.hub, COUNT(DISTINCT c.final_city) AS onward,
               CASE WHEN t.a_id IS NULL THEN 0 ELSE 1 END AS has_turnaround
        FROM c LEFT JOIN t ON t.a_id = c.a_id
        GROUP BY c.a_id, c.hub, t.a_id ORDER BY has_turnaround DESC, onward DESC, c.a_id""")
    scenario = cur.fetchone()
    cur.execute(f"SELECT FlightNumber, Airline, OriginCity, DestCity, DepartTime, ArriveTime FROM dbo.Flights WHERE FlightID = {scenario['a_id']}")
    f = cur.fetchone()
    print("  " + kc._c("32", "✓") + " " + f"Disrupted flight: Flights#{scenario['a_id']} {f['FlightNumber']} {f['Airline']}, "
          f"{f['OriginCity']} {str(f['DepartTime'])[:5]} -> {f['DestCity']} {str(f['ArriveTime'])[:5]} "
          f"({scenario['onward']} onward destinations)")

    # 3. Itineraries: connections from the disrupted flight, two that end at the hub, and background traffic
    cur.execute(f"""WITH c AS ({CONNECTIONS}), s AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY final_city ORDER BY buffer_min, b_id) AS rn
            FROM c WHERE a_id = {scenario['a_id']})
        SELECT TOP ({SCENARIO_CONNECTIONS}) a_id, b_id, final_city, buffer_min FROM s WHERE rn = 1 ORDER BY buffer_min""")
    itineraries = [dict(r, legs=[r["a_id"], r["b_id"]]) for r in cur.fetchall()]
    itineraries += [{"legs": [scenario["a_id"]], "final_city": scenario["hub"]} for _ in range(2)]
    cur.execute(f"""WITH c AS ({CONNECTIONS})
        SELECT TOP ({BACKGROUND}) a_id, b_id, final_city FROM c WHERE a_id <> {scenario['a_id']}
        ORDER BY CHECKSUM(a_id * 31 + b_id)""")
    itineraries += [dict(r, legs=[r["a_id"], r["b_id"]]) for r in cur.fetchall()]

    # 4. One booking per itinerary, with a hotel from the arrival day and a tour the next day
    cities = {i["final_city"] for i in itineraries}
    pick = {}
    for city in cities:
        cur.execute("SELECT TOP 40 HotelID FROM dbo.Hotels WHERE City = %s ORDER BY HotelID", (city,))
        hotels = [r["HotelID"] for r in cur.fetchall()]
        cur.execute("SELECT TOP 40 ActivityID FROM dbo.Activities WHERE City = %s ORDER BY ActivityID", (city,))
        acts = [r["ActivityID"] for r in cur.fetchall()]
        cur.execute("SELECT MIN(DestinationID) AS d FROM dbo.Destinations WHERE DisplayName = %s", (city,))
        pick[city] = (hotels, acts, cur.fetchone()["d"])
    cur.execute(f"SELECT TOP ({len(itineraries)}) UserID FROM dbo.Users ORDER BY CHECKSUM(UserID * 7)")
    users = [r["UserID"] for r in cur.fetchall()]

    hotel_rows = act_rows = 0
    for n, it in enumerate(itineraries):
        hotels, acts, dest_id = pick[it["final_city"]]
        cur.execute("""INSERT INTO dbo.Bookings (UserID, DestinationID, BookingDate, TravelStartDate, TravelEndDate, TotalAmount, Status)
                       OUTPUT INSERTED.BookingID
                       VALUES (%s, %s, %s, %s, DATEADD(DAY, 4, %s), 0, 'Confirmed')""",
                    (users[n], dest_id, SENTINEL, DAY, DAY))
        booking = cur.fetchone()["BookingID"]
        if n == 0:
            first_booking = booking   # the booking with the tightest connection, for the audit step
        for leg in it["legs"]:
            cur.execute("""INSERT INTO dbo.BookingFlights (BookingID, FlightID, SeatClass, Price)
                           SELECT %s, FlightID, CabinClass, Price FROM dbo.Flights WHERE FlightID = %s""", (booking, leg))
        if hotels:
            cur.execute("""INSERT INTO dbo.BookingHotels (BookingID, HotelID, CheckInDate, CheckOutDate, RoomType, Price)
                           SELECT %s, HotelID, %s, DATEADD(DAY, 4, %s), 'Family', PricePerNight * 4 FROM dbo.Hotels WHERE HotelID = %s""",
                        (booking, DAY, DAY, hotels[n % len(hotels)]))
            hotel_rows += 1
        if acts:
            cur.execute("""INSERT INTO dbo.BookingActivities (BookingID, ActivityID, ActivityDate, Participants, Price)
                           SELECT %s, ActivityID, DATEADD(DAY, 1, %s), 2, Price * 2 FROM dbo.Activities WHERE ActivityID = %s""",
                        (booking, DAY, acts[n % len(acts)]))
            act_rows += 1
        cur.execute("""UPDATE b SET TotalAmount = ISNULL((SELECT SUM(Price) FROM dbo.BookingFlights WHERE BookingID = b.BookingID), 0)
                         + ISNULL((SELECT SUM(Price) FROM dbo.BookingHotels WHERE BookingID = b.BookingID), 0)
                         + ISNULL((SELECT SUM(Price) FROM dbo.BookingActivities WHERE BookingID = b.BookingID), 0)
                       FROM dbo.Bookings b WHERE b.BookingID = %s""", (booking,))
    conn.commit()
    legs = sum(len(i["legs"]) for i in itineraries)
    print("  " + kc._c("32", "✓") + " " + f"Seeded {len(itineraries)} bookings: {legs} flight legs, {hotel_rows} hotel stays, {act_rows} tours")
    print(kc._c("2", f"    {SCENARIO_CONNECTIONS} bookings connect from the disrupted flight; 2 end at {scenario['hub']}"))

    # 5. Save the scenario for the lab commands: the flight to delay, and one rebooking to look up
    #    (the connection with the smallest buffer). Times are minutes after 00:00 on 10 July.
    arrive = int(str(f["ArriveTime"])[:2]) * 60 + int(str(f["ArriveTime"])[3:5])
    earliest = arrive + DELAY_MINUTES + MIN_CONNECT
    rebook_to = itineraries[0]["final_city"]
    env = os.path.expanduser("~/.dbops_disruption")
    with open(env, "w") as out:
        out.write(f'export DISRUPTED_FLIGHT={scenario["a_id"]}\n')
        out.write(f'export DISRUPTED_LABEL="{f["FlightNumber"]} {f["OriginCity"]} to {f["DestCity"]}"\n')
        out.write(f'export REBOOK_FROM="{scenario["hub"]}"\n')
        out.write(f'export REBOOK_TO="{rebook_to}"\n')
        out.write(f"export REBOOK_EARLIEST={earliest}\n")
        out.write(f"export FIRST_BOOKING={first_booking}\n")
    print("  " + kc._c("32", "✓") + " " + f"Saved to {env}: DISRUPTED_FLIGHT={scenario['a_id']} ({f['FlightNumber']} {f['OriginCity']} to {f['DestCity']}), "
          f"rebooking {scenario['hub']} to {rebook_to} from minute {earliest}")
    conn.close()


if __name__ == "__main__":
    main()
