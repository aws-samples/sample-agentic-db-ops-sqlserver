// SFO to JFK, hotel must have Airport Shuttle AND Free WiFi; free cancellation ranks first.
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
MATCH (h:Hotel)-[:NEAR]->(a),
      (h)-[:HAS_AMENITY]->(:Amenity {name: 'Airport Shuttle'}),
      (h)-[:HAS_AMENITY]->(:Amenity {name: 'Free WiFi'})
RETURN f.flightNumber AS flight, f.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price, h.cancellation AS cancellation
ORDER BY CASE h.cancellation WHEN 'free' THEN 0 ELSE 1 END, price
