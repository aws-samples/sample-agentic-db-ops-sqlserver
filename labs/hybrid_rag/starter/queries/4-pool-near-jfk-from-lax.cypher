// Hotels with a Pool near JFK, for travelers flying in from LAX.
MATCH (:Airport {code: 'LAX'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'}),
      (h:Hotel)-[:NEAR]->(a), (h)-[:HAS_AMENITY]->(:Amenity {name: 'Pool'})
RETURN DISTINCT h.name AS hotel, h.stars AS stars, h.pricePerNight AS price, f.flightNumber AS flight
