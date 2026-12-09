// SFO to JFK, direct or one stop through ANY airport, arriving before 20:00 (1200 minutes).
// A one-stop route needs at least $minConnect minutes between landing and the next departure.
// Parameter: minConnect (try 45, then 30)
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(:Airport {code: 'JFK'})
WHERE f.arrMin < 1200
RETURN 'direct' AS route, f.flightNumber AS flights, 0 AS connectionMin, f.arrival AS arrives
UNION
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f1:Flight)-[:ARRIVES_AT]->(mid:Airport)
      <-[:DEPARTS_FROM]-(f2:Flight)-[:ARRIVES_AT]->(:Airport {code: 'JFK'})
WHERE f2.depMin - f1.arrMin >= $minConnect AND f2.arrMin < 1200
RETURN '1 stop via ' + mid.code AS route, f1.flightNumber + ' + ' + f2.flightNumber AS flights,
       f2.depMin - f1.arrMin AS connectionMin, f2.arrival AS arrives
