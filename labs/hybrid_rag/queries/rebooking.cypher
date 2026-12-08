// Rebooking options to a destination: direct, or one stop with at least 45 minutes to connect,
// departing no earlier than $earliest (minutes after 00:00 on 10 July) with seats for the party.
// Parameters: from, to (city names), earliest (minutes), party (seats).
// sort: arriveMinutes
MATCH (:City {name: $from})<-[:DEPARTS_FROM]-(f:Flight)-[:ARRIVES_AT]->(:City {name: $to})
WHERE f.depart >= $earliest AND f.seatsLeft >= $party
RETURN 'direct' AS stops, f.number + ' ' + f.date + ' ' + f.departTime AS route,
       'Jul ' + toString(10 + f.arrive / 1440) + ' ' + f.arriveTime AS arrives,
       f.seatsLeft AS seats, f.record AS records, f.arrive AS arriveMinutes
UNION
MATCH (:City {name: $from})<-[:DEPARTS_FROM]-(a:Flight)-[:ARRIVES_AT]->(x:City)<-[:DEPARTS_FROM]-(b:Flight)-[:ARRIVES_AT]->(:City {name: $to})
WHERE a.depart >= $earliest AND b.depart >= a.arrive + 45 AND b.depart <= a.arrive + 360
  AND a.seatsLeft >= $party AND b.seatsLeft >= $party
RETURN 'one stop' AS stops, a.number + ' ' + a.date + ' ' + a.departTime + ' via ' + x.name + ', ' + b.number AS route,
       'Jul ' + toString(10 + b.arrive / 1440) + ' ' + b.arriveTime AS arrives,
       CASE WHEN a.seatsLeft < b.seatsLeft THEN a.seatsLeft ELSE b.seatsLeft END AS seats,
       a.record + ' + ' + b.record AS records, b.arrive AS arriveMinutes
