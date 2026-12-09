// Personalized: from Alex's home airport to JFK, hotels with free cancellation that have amenities
// Alex prefers. His preferences are edges to the same Amenity and Airline nodes the hotels and
// flights use, so a match is a shared neighbor.
MATCH (u:User {id: 'user_001'})-[:HOME_AIRPORT]->(home:Airport),
      (f:Flight)-[:DEPARTS_FROM]->(home),
      (f)-[:ARRIVES_AT]->(:Airport {code: 'JFK'})<-[:NEAR]-(h:Hotel),
      (u)-[:PREFERS]->(pref:Amenity)<-[:HAS_AMENITY]-(h)
WHERE h.cancellation = 'free'
OPTIONAL MATCH (f)-[:OPERATED_BY]->(al:Airline)<-[:PREFERS_AIRLINE]-(u)
RETURN f.flightNumber AS flight, f.arrival AS arrives, h.name AS hotel, h.pricePerNight AS price,
       collect(DISTINCT pref.name) AS matchedPreferences, al.code AS preferredAirline
