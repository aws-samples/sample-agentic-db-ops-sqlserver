// Hotels with a pool near JFK, for travelers arriving on a flight from LAX.
MATCH (:Airport {code: 'LAX'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
MATCH (h:Hotel)-[:NEAR]->(a), (h)-[:HAS_AMENITY]->(:Amenity {name: 'Pool'})
RETURN h.name AS hotel, h.stars AS stars, h.pricePerNight AS price, f.flightNumber AS flight
