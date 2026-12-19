// Every flight into JFK, with a hotel near JFK that has free cancellation (flight -> airport <- hotel).
MATCH (f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'}), (h:Hotel)-[:NEAR]->(a)
WHERE h.cancellation = 'free'
RETURN f.flightNumber AS flight, f.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price, h.stars AS stars
ORDER BY arrives
