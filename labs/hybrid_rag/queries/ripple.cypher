// Who is on the delayed flight, which onward connection each booking loses,
// and which hotel night and tour depend on it. Parameters: flight (FlightID), delay (minutes).
MATCH (f:Flight {id: $flight})<-[:HAS_FLIGHT]-(b:Booking)
OPTIONAL MATCH (b)-[:HAS_FLIGHT]->(next:Flight)<-[c:CONNECTS_TO]-(f)
OPTIONAL MATCH (b)-[s:STAYS_AT]->(h:Hotel)
OPTIONAL MATCH (b)-[t:BOOKED_TOUR]->(tour:Tour)
WITH b, next, c, h, s, tour, t,
     CASE WHEN c IS NULL THEN null ELSE c.bufferMinutes - $delay END AS bufferAfterDelay
RETURN b.record AS booking,
       coalesce(next.number + ' to ' + next.dest, 'ends here') AS onward,
       bufferAfterDelay,
       CASE WHEN bufferAfterDelay IS NULL THEN 'arrives late'
            WHEN bufferAfterDelay < 45 THEN 'MISSED' ELSE 'ok' END AS connection,
       h.name + ' (' + s.checkIn + ')' AS hotel, h.record AS hotelRecord,
       tour.name + ' (' + t.date + ')' AS tour, tour.record AS tourRecord
ORDER BY bufferAfterDelay
