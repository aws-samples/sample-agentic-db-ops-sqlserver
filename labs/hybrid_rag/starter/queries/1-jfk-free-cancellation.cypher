// Flights from SFO to JFK, and hotels near JFK with free cancellation (two hops from the flight).
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
MATCH (h:Hotel)-[:NEAR]->(a)
WHERE h.cancellation = 'free'
RETURN f.flightNumber AS flight, f.departure AS departs, f.arrival AS arrives,
       h.name AS hotel, h.stars AS stars, h.pricePerNight AS price
ORDER BY price
