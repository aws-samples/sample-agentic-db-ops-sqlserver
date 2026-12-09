// Personalized: Alex flies from his home airport on his preferred airline, to JFK, and the hotel
// must have every amenity he prefers. His preferences are edges to the same Amenity nodes.
MATCH (u:User {id: 'user_001'})-[:PREFERS_AIRLINE]->(al:Airline)
MATCH (home:Airport {code: u.homeAirport})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'}),
      (f)-[:OPERATED_BY]->(al)
MATCH (u)-[:PREFERS]->(pref:Amenity)
WITH u, f, a, collect(pref) AS prefs
MATCH (h:Hotel)-[:NEAR]->(a)
WHERE all(p IN prefs WHERE (h)-[:HAS_AMENITY]->(p)) AND h.cancellation = 'free'
RETURN f.flightNumber AS flight, f.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price,
       [p IN prefs | p.name] AS matchedPreferences
