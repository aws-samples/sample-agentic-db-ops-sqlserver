// Under $300 a night, 4 stars or more, free cancellation, near JFK, with all amenities listed.
MATCH (h:Hotel)-[:NEAR]->(:Airport {code: 'JFK'})
WHERE h.pricePerNight <= 300 AND h.stars >= 4 AND h.cancellation = 'free'
OPTIONAL MATCH (h)-[:HAS_AMENITY]->(am:Amenity)
RETURN h.name AS hotel, h.stars AS stars, h.pricePerNight AS price, collect(am.name) AS amenities
ORDER BY price
