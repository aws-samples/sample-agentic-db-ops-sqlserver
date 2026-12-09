// SFO to JFK, direct or one stop, arriving before 20:00, with an airport-shuttle hotel near JFK.
// A one-stop route needs the second flight to leave after the first one lands.
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
WHERE f.arrival < '20:00'
MATCH (h:Hotel)-[:NEAR]->(a), (h)-[:HAS_AMENITY]->(:Amenity {name: 'Airport Shuttle'})
RETURN 'direct' AS route, f.flightNumber AS flights, f.arrival AS arrives, h.name AS hotel
UNION
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f1:Flight)-[:ARRIVES_AT]->(mid:Airport)
      <-[:DEPARTS_FROM]-(f2:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
WHERE f2.departure > f1.arrival AND f2.arrival < '20:00'
MATCH (h:Hotel)-[:NEAR]->(a), (h)-[:HAS_AMENITY]->(:Amenity {name: 'Airport Shuttle'})
RETURN '1 stop via ' + mid.code AS route, f1.flightNumber + ' + ' + f2.flightNumber AS flights, f2.arrival AS arrives, h.name AS hotel
