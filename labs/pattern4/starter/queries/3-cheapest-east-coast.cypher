// Cheapest hotels near an East Coast airport (JFK, LGA, MIA) that has a direct flight from SFO.
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(:Flight)-[:ARRIVES_AT]->(a:Airport), (h:Hotel)-[:NEAR]->(a)
WHERE a.code IN ['JFK', 'LGA', 'MIA']
RETURN DISTINCT a.code AS airport, h.name AS hotel, h.pricePerNight AS price, h.cancellation AS cancellation
ORDER BY price
LIMIT 5
