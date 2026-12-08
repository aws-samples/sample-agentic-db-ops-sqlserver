// Rebooking options to a destination: direct, or one stop with at least 45 minutes to connect,
// departing no earlier than $earliest (minutes after 00:00 on 10 July) with seats for the party.
// Parameters: from, to (city names), earliest (minutes), party (seats).
MATCH (:City {name: $from})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(:City {name: $to})
WHERE f.depart >= $earliest AND f.seatsLeft >= $party
RETURN f.number + ' ' + f.date + ' ' + f.departTime AS route, f.record AS records,
       f.arrive AS arrivesAt, 'direct' AS stops
UNION
MATCH (:City {name: $from})<-[:DEPARTS_FROM]-(a:Flight)-[:ARRIVES_AT]->(x:City)<-[:DEPARTS_FROM]-(b:Flight)-[:ARRIVES_AT]->(:City {name: $to})
WHERE a.depart >= $earliest AND b.depart >= a.arrive + 45 AND b.depart <= a.arrive + 360
  AND a.seatsLeft >= $party AND b.seatsLeft >= $party
RETURN a.number + ' ' + a.date + ' ' + a.departTime + ' via ' + x.name + ', then ' + b.number + ' ' + b.departTime AS route,
       a.record + ' + ' + b.record AS records, b.arrive AS arrivesAt, 'one stop' AS stops
