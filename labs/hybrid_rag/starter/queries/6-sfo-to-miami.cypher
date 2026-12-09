// SFO to Miami: there is no direct flight, so look for one stop anywhere, with hotels near MIA.
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f1:Flight)-[:ARRIVES_AT]->(mid:Airport)
      <-[:DEPARTS_FROM]-(f2:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'MIA'})
WHERE f2.departure > f1.arrival
MATCH (h:Hotel)-[:NEAR]->(a)
RETURN '1 stop via ' + mid.code AS route, f1.flightNumber + ' + ' + f2.flightNumber AS flights,
       f2.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price
ORDER BY price
