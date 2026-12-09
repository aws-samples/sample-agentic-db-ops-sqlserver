// SFO to Miami with one stop and at least 45 minutes to connect, plus a hotel near MIA.
// The right answer here is NO rows: there is no direct flight, and no connection works on timing.
// Remove the WHERE line to see the "itineraries" that cannot be flown.
MATCH (:Airport {code: 'SFO'})<-[:DEPARTS_FROM]-(f1:Flight)-[:ARRIVES_AT]->(mid:Airport)
      <-[:DEPARTS_FROM]-(f2:Flight)-[:ARRIVES_AT]->(a:Airport {code: 'MIA'}),
      (h:Hotel)-[:NEAR]->(a)
WHERE f2.depMin - f1.arrMin >= 45
RETURN f1.flightNumber + ' + ' + f2.flightNumber AS flights, mid.code AS via, f2.arrival AS arrives,
       h.name AS hotel, h.pricePerNight AS price
