// Personalized: Alex flies from his home airport on his preferred airline to JFK, and the hotel
// must have every amenity he prefers. His preferences are edges to the same Amenity nodes the
// hotels use, so "has every preference" is a count of shared neighbors.
MATCH (u:User {id: 'user_001'})-[:PREFERS_AIRLINE]->(al:Airline)
MATCH (home:Airport) WHERE home.code = u.homeAirport
MATCH (home)<-[:DEPARTS_FROM]-(f:Flight)-[:OPERATED_BY]->(al)
MATCH (f)-[:ARRIVES_AT]->(a:Airport {code: 'JFK'})
MATCH (u)-[:PREFERS]->(pref:Amenity)
WITH u, f, a, count(pref) AS wanted
MATCH (h:Hotel)-[:NEAR]->(a)
WHERE h.cancellation = 'free'
MATCH (h)-[:HAS_AMENITY]->(m:Amenity)<-[:PREFERS]-(u)
WITH f, h, wanted, count(DISTINCT m) AS matched, collect(DISTINCT m.name) AS matchedPreferences
WHERE matched = wanted
RETURN f.flightNumber AS flight, f.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price, matchedPreferences
