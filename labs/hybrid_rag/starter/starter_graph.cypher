// A tiny travel graph: 8 airports, 4 airlines, 20 flights, 10 hotels, 10 amenities, 1 traveler.
// Each statement below runs as its own request (load_starter_graph.py splits on the "// ---" lines).
// Later statements MATCH the nodes earlier ones created. Every node carries the label Starter,
// so this graph can be cleared without touching the other graphs in Neptune.
// Times are local clock times. depMin and arrMin are the same times as minutes after midnight
// (09:30 = 570), so a connection check is simple subtraction.

// --- airports
UNWIND [
  {code:'SFO', city:'San Francisco', tz:'America/Los_Angeles'}, {code:'LAX', city:'Los Angeles', tz:'America/Los_Angeles'},
  {code:'JFK', city:'New York', tz:'America/New_York'},         {code:'LGA', city:'New York', tz:'America/New_York'},
  {code:'ORD', city:'Chicago', tz:'America/Chicago'},           {code:'MIA', city:'Miami', tz:'America/New_York'},
  {code:'SEA', city:'Seattle', tz:'America/Los_Angeles'},       {code:'DEN', city:'Denver', tz:'America/Denver'}
] AS r
CREATE (:Airport:Starter {code: r.code, city: r.city, country: 'USA', timezone: r.tz})

// --- airlines
UNWIND [{code:'UA', name:'United Airlines'}, {code:'AA', name:'American Airlines'},
        {code:'DL', name:'Delta Air Lines'}, {code:'B6', name:'JetBlue'}] AS r
CREATE (:Airline:Starter {code: r.code, name: r.name})

// --- amenities: one shared node each
UNWIND ['Free WiFi','Airport Shuttle','Gym','Pool','Rooftop Pool','Historic Design','Spa','Ocean View','Pet Friendly','Free Breakfast'] AS name
CREATE (:Amenity:Starter {name: name})

// --- flights
UNWIND [
  {fn:'UA123', o:'SFO', d:'LAX', al:'UA', dep:'08:00', arr:'09:30', depMin:480,  arrMin:570,  dur:90},
  {fn:'AA456', o:'SFO', d:'LAX', al:'AA', dep:'12:00', arr:'13:35', depMin:720,  arrMin:815,  dur:95},
  {fn:'UA789', o:'SFO', d:'JFK', al:'UA', dep:'07:00', arr:'15:30', depMin:420,  arrMin:930,  dur:330},
  {fn:'UA200', o:'SFO', d:'ORD', al:'UA', dep:'09:00', arr:'15:00', depMin:540,  arrMin:900,  dur:240},
  {fn:'UA201', o:'ORD', d:'JFK', al:'UA', dep:'16:00', arr:'19:30', depMin:960,  arrMin:1170, dur:150},
  {fn:'AA100', o:'LAX', d:'JFK', al:'AA', dep:'10:00', arr:'18:30', depMin:600,  arrMin:1110, dur:330},
  {fn:'B6500', o:'JFK', d:'MIA', al:'B6', dep:'09:00', arr:'12:15', depMin:540,  arrMin:735,  dur:195},
  {fn:'DL300', o:'JFK', d:'MIA', al:'DL', dep:'14:00', arr:'17:20', depMin:840,  arrMin:1040, dur:200},
  {fn:'UA450', o:'SFO', d:'SEA', al:'UA', dep:'11:00', arr:'14:00', depMin:660,  arrMin:840,  dur:180},
  {fn:'DL600', o:'SEA', d:'JFK', al:'DL', dep:'13:00', arr:'21:00', depMin:780,  arrMin:1260, dur:300},
  {fn:'AA700', o:'LAX', d:'ORD', al:'AA', dep:'08:30', arr:'14:45', depMin:510,  arrMin:885,  dur:255},
  {fn:'UA800', o:'ORD', d:'DEN', al:'UA', dep:'16:30', arr:'20:00', depMin:990,  arrMin:1200, dur:270},
  {fn:'B6200', o:'LGA', d:'MIA', al:'B6', dep:'07:45', arr:'11:00', depMin:465,  arrMin:660,  dur:195},
  {fn:'DL900', o:'JFK', d:'ORD', al:'DL', dep:'10:15', arr:'13:30', depMin:615,  arrMin:810,  dur:255},
  {fn:'UA950', o:'ORD', d:'SFO', al:'UA', dep:'15:00', arr:'18:15', depMin:900,  arrMin:1095, dur:315},
  {fn:'AA110', o:'MIA', d:'JFK', al:'AA', dep:'09:30', arr:'12:45', depMin:570,  arrMin:765,  dur:195},
  {fn:'DL250', o:'SEA', d:'LAX', al:'DL', dep:'18:00', arr:'21:15', depMin:1080, arrMin:1275, dur:195},
  {fn:'UA300', o:'DEN', d:'JFK', al:'UA', dep:'06:30', arr:'14:00', depMin:390,  arrMin:840,  dur:330},
  {fn:'B6400', o:'JFK', d:'LGA', al:'B6', dep:'12:30', arr:'15:45', depMin:750,  arrMin:945,  dur:195},
  {fn:'AA880', o:'LAX', d:'DEN', al:'AA', dep:'17:00', arr:'20:30', depMin:1020, arrMin:1230, dur:150}
] AS r
MATCH (o:Airport:Starter {code: r.o}), (d:Airport:Starter {code: r.d}), (al:Airline:Starter {code: r.al})
CREATE (f:Flight:Starter {flightNumber: r.fn, departure: r.dep, arrival: r.arr, depMin: r.depMin, arrMin: r.arrMin, durationMin: r.dur})
CREATE (f)-[:DEPARTS_FROM]->(o), (f)-[:ARRIVES_AT]->(d), (f)-[:OPERATED_BY]->(al)

// --- hotels, linked to the shared amenity nodes
UNWIND [
  {name:'Hilton JFK',           stars:4, cancel:'free',     price:289, ap:'JFK', km:3.2,  am:['Free WiFi','Airport Shuttle','Gym']},
  {name:'Marriott JFK',         stars:4, cancel:'flexible', price:265, ap:'JFK', km:4.1,  am:['Free WiFi','Pool']},
  {name:'TWA Hotel',            stars:5, cancel:'strict',   price:420, ap:'JFK', km:0.5,  am:['Rooftop Pool','Historic Design']},
  {name:'Hyatt SFO',            stars:4, cancel:'free',     price:310, ap:'SFO', km:2.8,  am:['Free WiFi','Airport Shuttle']},
  {name:'Westin LAX',           stars:4, cancel:'free',     price:275, ap:'LAX', km:1.9,  am:['Pool','Gym']},
  {name:'Courtyard ORD',        stars:3, cancel:'free',     price:189, ap:'ORD', km:5.5,  am:['Free WiFi']},
  {name:'Four Seasons Miami',   stars:5, cancel:'flexible', price:550, ap:'MIA', km:12.0, am:['Spa','Ocean View']},
  {name:'Hilton Miami Airport', stars:4, cancel:'free',     price:210, ap:'MIA', km:2.1,  am:['Airport Shuttle','Pool']},
  {name:'Kimpton Seattle',      stars:4, cancel:'free',     price:295, ap:'SEA', km:18.0, am:['Pet Friendly']},
  {name:'Hyatt Place DEN',      stars:3, cancel:'free',     price:175, ap:'DEN', km:4.8,  am:['Free Breakfast']}
] AS r
MATCH (a:Airport:Starter {code: r.ap})
CREATE (h:Hotel:Starter {name: r.name, stars: r.stars, cancellation: r.cancel, pricePerNight: r.price})
CREATE (h)-[:NEAR {distanceKm: r.km}]->(a)
WITH h, r
UNWIND r.am AS amName
MATCH (am:Amenity:Starter {name: amName})
CREATE (h)-[:HAS_AMENITY]->(am)

// --- a traveler, linked to the existing amenity, airline and airport nodes
MATCH (shuttle:Amenity:Starter {name: 'Airport Shuttle'}), (wifi:Amenity:Starter {name: 'Free WiFi'}),
      (ua:Airline:Starter {code: 'UA'}), (home:Airport:Starter {code: 'SFO'})
CREATE (u:User:Starter {id: 'user_001', name: 'Alex'})
CREATE (u)-[:PREFERS]->(shuttle), (u)-[:PREFERS]->(wifi), (u)-[:PREFERS_AIRLINE]->(ua), (u)-[:HOME_AIRPORT]->(home)
