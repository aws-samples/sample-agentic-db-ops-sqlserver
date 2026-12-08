// Aircraft ripple without a tail number: a same-airline departure 45-90 minutes after
// the delayed flight lands may use the same aircraft. With a 45-minute minimum turn,
// it inherits the delay minus its spare ground time. Parameters: flight, delay (minutes).
MATCH (f:Flight {id: $flight})-[t:POTENTIAL_TURNAROUND]->(g:Flight)
WITH g, t, $delay - (t.groundMinutes - 45) AS delayPassedOn
WHERE delayPassedOn > 0
OPTIONAL MATCH (g)<-[:HAS_FLIGHT]-(b:Booking)
RETURN g.record AS flight, g.number + ' ' + g.origin + ' to ' + g.dest AS nextRotation,
       g.departTime AS scheduled, t.groundMinutes AS groundMinutes, delayPassedOn,
       count(b) AS bookingsOnIt
ORDER BY delayPassedOn DESC
