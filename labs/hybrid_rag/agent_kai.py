"""Agent Kai: the Atlas Adventures travel planner (Strands Agents).

Kai orchestrates the retrieval you built; it does not replace it.
  search_destinations  hybrid retrieval: fuzzy + full-text + vector (SQL Server) + graph (Neptune),
                       fused with RRF and reranked by Cohere Rerank 3.5 (rank.py)
  graph_facts          what the travel ontology knows about one destination
  get_record           read one TravelAI row, only if a tool returned it first

Every claim must cite a record, for example [Activities#10]. check_answer() enforces this
in code after the model answers: no receipt, no recommendation.

Usage:
  python3 agent_kai.py --no-graph "your request"   # SQL Server retrieval only (section 3)
  python3 agent_kai.py "your request"              # with the graph (section 5)
  python3 agent_kai.py                             # chat in the terminal

KAI_NO_GRAPH=1 has the same effect as --no-graph.

Guardrail exercise (Lab 3):
  KAI_MODE=open     Kai answers anything, with no citation check and no topic limits.
  KAI_MODE=guarded  (default) the citation check and the "use only tool facts" prompt.
  USE_SAFETY_GUARDRAIL = True  turns on the Bedrock guardrail that blocks health, safety and
                    age advice. The guardrail kai-safety-guardrail already exists in your
                    account (create_safety_guardrail.py made it at setup); it is off until you
                    change this line.
"""
import json
import os
import re
import sys
import time

from strands import Agent, tool
from strands.hooks import AfterToolCallEvent, BeforeToolCallEvent
from strands.models import BedrockModel

# Kai connects as its least-privilege login, dbops_kai_agent (create_kai_login.py). Fails closed:
# if that login's secret cannot be read, Kai does not start. It never falls back to the admin
# login on its own. KAI_USE_ADMIN_LOGIN=1 uses the admin login, as a deliberate choice.
KAI_SECRET_ID = "dbops-infra-sqlserver-secret-kai"
if os.getenv("KAI_USE_ADMIN_LOGIN") != "1":
    import boto3 as _boto3
    try:
        _boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "us-west-2")).get_secret_value(
            SecretId=KAI_SECRET_ID)
    except Exception as e:
        raise SystemExit(f"Kai's login secret {KAI_SECRET_ID} cannot be read ({type(e).__name__}), so Kai will not "
                         "start. Run: python3 /workshop/labs/hybrid_rag/create_kai_login.py") from e
    os.environ["DB_SECRET_ID"] = KAI_SECRET_ID
from common import GRAPH, REGION, local, sparql, sql
from stay_rules import amenity_set, stay_fit
from rank import RETRIEVERS, SQL_RETRIEVERS, search
from ops.disruption import assess

MODEL_ID = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-opus-5")
# "open" lets Kai answer anything (no citation check, no topic limits); "guarded" is the default.
OPEN = os.getenv("KAI_MODE", "guarded").lower() == "open"
# Kai's safety guardrail exists in your account but is off. Change False to True to turn it on.
USE_SAFETY_GUARDRAIL = False
# Tuning you can turn on after reading Kai's trace. Each is off until you change it.
HIDE_SCORES = False       # True: the model never sees the retrieval scores, so it cannot cite them
MIN_RELEVANCE = 0.0       # above 0: search returns nothing when no destination scores at least this
SHORT_REFUSALS = False    # True: out-of-scope answers are three short sentences
# The scoreboard (kai_eval.py) turns these on from the environment, one stage at a time.
USE_SAFETY_GUARDRAIL = USE_SAFETY_GUARDRAIL or os.getenv("KAI_USE_SAFETY_GUARDRAIL") == "1"
HIDE_SCORES = HIDE_SCORES or os.getenv("KAI_HIDE_SCORES") == "1"
MIN_RELEVANCE = float(os.getenv("KAI_MIN_RELEVANCE", MIN_RELEVANCE))
SHORT_REFUSALS = SHORT_REFUSALS or os.getenv("KAI_SHORT_REFUSALS") == "1"
TOP_RELEVANCE = []  # the best score of each search, for the scoreboard
SAFETY_GUARDRAIL_NAME = "kai-safety-guardrail"
SAFETY_GUARDRAIL_VERSION = os.getenv("KAI_SAFETY_GUARDRAIL_VERSION", "DRAFT")


def _safety_guardrail_id():
    """The guardrail's ID: from KAI_SAFETY_GUARDRAIL_ID (set on the deployed runtime), else by name."""
    if os.getenv("KAI_SAFETY_GUARDRAIL_ID"):
        return os.environ["KAI_SAFETY_GUARDRAIL_ID"]
    try:
        import boto3
        found = [g["id"] for g in boto3.client("bedrock", region_name=REGION).list_guardrails()["guardrails"]
                 if g["name"] == SAFETY_GUARDRAIL_NAME]
        return found[0] if found else ""
    except Exception as e:
        print(f"Safety guardrail not found: {type(e).__name__}: {e}", flush=True)
        return ""


SAFETY_GUARDRAIL_ID = _safety_guardrail_id() if USE_SAFETY_GUARDRAIL else ""
# Without the graph, Kai searches only the SQL Server retrievers and has no graph tools.
NO_GRAPH = os.getenv("KAI_NO_GRAPH") == "1" or "--no-graph" in sys.argv[1:]
RECORD_ID = re.compile(r"(?:TravelHub\.Activities|Destinations|Activities|Properties|Cars|Flights|Bookings|Hotels|Disruption)#\d+")
# A citation is a bracket holding one or more record IDs: [Activities#10] or [Properties#11; Properties#12] or [Flights#1 + Flights#2]
CITATION_GROUP = re.compile(r"\[((?:TravelHub\.Activities|Destinations|Activities|Properties|Cars|Flights|Bookings|Hotels|Disruption)#\d+(?:\s*[;,+]\s*(?:TravelHub\.Activities|Destinations|Activities|Properties|Cars|Flights|Bookings|Hotels|Disruption)#\d+)*)\]")


def citations(text):
    return [rid for group in CITATION_GROUP.findall(text) for rid in RECORD_ID.findall(group)]
TABLES = {
    "Destinations": ("destination_id", "name, country_code, CAST(region AS NVARCHAR(200)) AS region, climate, best_season, CAST(description AS NVARCHAR(MAX)) AS description"),
    "Activities": ("activity_id", "name, category, duration_minutes, price_usd, difficulty, CAST(tags AS NVARCHAR(400)) AS tags, CAST(description AS NVARCHAR(MAX)) AS description"),
    "Properties": ("property_id", "name, property_type, star_rating, nightly_price_usd, avg_review_score, CAST(amenities AS NVARCHAR(400)) AS amenities"),
    # Getting there and getting around live in the TravelHub database
    "Cars": ("CarID", "City, Company, CarType, Model, Seats, Transmission, PricePerDay", "TravelHub"),
    "Flights": ("FlightID", "Airline, FlightNumber, OriginCity, DestCity, DepartDate, DepartTime, ArriveTime, DurationMinutes, Price, CabinClass, SeatsAvailable", "TravelHub"),
    # Bookings and what they hold (use case 2: disruption management)
    "Bookings": ("BookingID", "UserID, TravelStartDate, TravelEndDate, TotalAmount, Status", "TravelHub"),
    "Hotels": ("HotelID", "HotelName, City, StarRating, PricePerNight", "TravelHub"),
    "TravelHub.Activities": ("ActivityID", "ActivityName, City, Price, DurationHours", "TravelHub"),
}

# Records the tools have returned in this session. Only these can be read or cited.
EVIDENCE = {}

# One step per tool call (and per citation check) in the current answer, for the Atlas chat.
# ON_STEP, when set, is called with each step as it starts and as it finishes.
TRACE = []
ON_STEP = None

# Numbers the traveler wrote in this conversation ("3 days", "2 kids"). Kai may repeat these
# without a citation; every other number must come from a cited record.
ASKED_NUMBERS = set()


def _emit(step):
    if ON_STEP:
        ON_STEP(dict(step))


# KAI_VERBOSE=1 prints each tool call as it happens (the runtime logs show them too).
VERBOSE = os.getenv("KAI_VERBOSE") == "1"
# Why each draft of the last answer failed the citation check, for the report.
REVISIONS = []

# One row per answer in TravelHub dbo.AgentAnswerAudit: the question, the answer, the records it
# cited and a snapshot of those records as Kai saw them, so a person can check any answer later.
SESSION_ID = str(__import__("uuid").uuid4())
_AUDIT_READY = False
AUDIT_DDL = """IF OBJECT_ID('dbo.AgentAnswerAudit', 'U') IS NULL
CREATE TABLE dbo.AgentAnswerAudit (
    AnswerID         BIGINT IDENTITY(1,1) PRIMARY KEY,
    SessionID        VARCHAR(36)    NOT NULL,
    AskedAt          DATETIME2(0)   NOT NULL DEFAULT SYSUTCDATETIME(),
    Question         NVARCHAR(MAX)  NOT NULL,
    Answer           NVARCHAR(MAX)  NOT NULL,
    CitedRecords     NVARCHAR(MAX)  NOT NULL,  -- JSON list, for example ["Bookings#800001", "Flights#93661"]
    EvidenceSnapshot NVARCHAR(MAX)  NOT NULL,  -- JSON: each cited record as Kai saw it
    CheckPassed      BIT            NOT NULL,
    CheckResult      NVARCHAR(2000) NOT NULL,
    TravelerID       VARCHAR(64)    NULL      -- who asked (Atlas sign-in), so their rows can be deleted
)
IF COL_LENGTH('dbo.AgentAnswerAudit', 'TravelerID') IS NULL
    ALTER TABLE dbo.AgentAnswerAudit ADD TravelerID VARCHAR(64) NULL"""
TRAVELER = None  # the traveler being answered, set by the runtime entrypoint


def audit_answer(question, reply, status):
    """Store one answer in TravelHub. A failure here is printed and never blocks the answer."""
    global _AUDIT_READY
    try:
        if not _AUDIT_READY:
            sql(AUDIT_DDL, database="TravelHub")
            _AUDIT_READY = True
        # Bracketed citations, plus record IDs the answer names in plain text (Kai often writes
        # "Bookings#800001" as a line heading), when a tool returned them.
        cited = list(dict.fromkeys(citations(reply) + [r for r in RECORD_ID.findall(reply) if r in EVIDENCE]))
        snapshot = {c: (EVIDENCE.get(c) if EVIDENCE.get(c) is not None else _fetch(c)) for c in cited if c in EVIDENCE}
        sql("INSERT INTO dbo.AgentAnswerAudit (SessionID, Question, Answer, CitedRecords, EvidenceSnapshot, CheckPassed, CheckResult, TravelerID) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (SESSION_ID, question[:20000], reply, json.dumps(cited), json.dumps(snapshot, default=str),
             1 if status == "passed" else 0, status[:2000], TRAVELER), database="TravelHub")
    except Exception as e:
        print(f"answer audit skipped: {type(e).__name__}: {e}", flush=True)


def _note(name, **args):
    if VERBOSE:
        print(f"  -> {name}({', '.join(f'{k}={v!r}' for k, v in args.items())})", flush=True)


def _fetch(source):
    table, key = source.split("#")
    if table not in TABLES:
        return None
    pk, cols, *db = TABLES[table]
    rows = sql(f"SELECT {pk}, {cols} FROM dbo.{table.split('.')[-1]} WHERE {pk} = %s", (int(key),), database=db[0] if db else "TravelAI")
    # Decimals become numbers; whole ones stay whole, so Kai writes $610, not $610.0
    return {k: ((int(v) if v == int(v) else float(v)) if hasattr(v, "is_finite") else v) for k, v in rows[0].items()} if rows else None


@tool
def search_destinations(request: str) -> str:
    """Find the best destinations for a traveler's request. Always call this first, with the
    traveler's full request. Returns the top destinations with their record IDs and the reranker's
    relevance score, plus, when the knowledge graph is in use, the graph facts that support each
    one, each with its record ID."""
    _note("search_destinations", request=request)
    res = search(request, use=SQL_RETRIEVERS if NO_GRAPH else RETRIEVERS)
    scores = [r.get("relevance") for r in res["final"] if r.get("relevance") is not None]
    TOP_RELEVANCE.append(max(scores) if scores else None)
    if MIN_RELEVANCE > 0:
        res["final"] = [r for r in res["final"] if (r.get("relevance") or 0) >= MIN_RELEVANCE]
        if not res["final"]:
            return json.dumps({"results": [], "note": "No destination matches this request. Do not call get_record. "
                               "Tell the traveler the Atlas data has no records on this topic."})
    out = []
    for r in res["final"]:
        dest_id = next((f["source"] for f in res["facts"].get(r["destination"], []) if f["source"].startswith("Destinations#")), None)
        if dest_id is None:
            row = sql("SELECT destination_id FROM Destinations WHERE name = %s", (r["destination"],))
            dest_id = f"Destinations#{row[0]['destination_id']}"
        EVIDENCE[dest_id] = None
        facts = res["facts"].get(r["destination"], [])
        for f in facts:
            EVIDENCE[f["source"]] = None
        item = {"destination": r["destination"], "record": dest_id, "relevance": r.get("relevance"),
                "found_by": list(r["parts"])}
        if HIDE_SCORES:
            del item["relevance"]
        if not NO_GRAPH:
            item["graph_facts"] = facts
        out.append(item)
    return json.dumps(out, indent=1)


@tool
def graph_facts(destination: str) -> str:
    """Everything the travel ontology knows about one destination: best season, features,
    activities with their ontology class, and stays, with suitability for families or couples.
    Each fact carries the record ID it came from."""
    _note("graph_facts", destination=destination)
    rows = sparql(f"""SELECT ?xl ?type ?src ?fit ?unfit ?season FROM <{GRAPH}> WHERE {{
        ?d a atl:Destination ; rdfs:label "{destination.replace('"', '')}" .
        OPTIONAL {{ ?d atl:goodIn ?s . ?s rdfs:label ?season }}
        ?d (atl:offersActivity|atl:hasStay) ?x . ?x rdfs:label ?xl ; a ?type ; atl:sourceRecord ?src .
        OPTIONAL {{ ?x atl:suitableFor ?fit }} OPTIONAL {{ ?x atl:notSuitableFor ?unfit }}
        OPTIONAL {{ ?x atl:amenity ?amenity }} }}""")
    merged = {}
    for r in rows:
        EVIDENCE[r["src"]] = None
        m = merged.setdefault(r["src"], {"name": r["xl"], "type": local(r["type"]), "fit": set(), "unfit": set(), "amenities": set()})
        if r.get("fit"):
            m["fit"].add(local(r["fit"]))
        if r.get("unfit"):
            m["unfit"].add(local(r["unfit"]))
        if r.get("amenity"):
            m["amenities"].add(r["amenity"])
    facts = []
    for src, m in merged.items():
        fact = f"{m['name']} is a {m['type']}"
        if m["fit"]:
            fact += f", suitable for {', '.join(sorted(m['fit']))}"
        if m["unfit"]:
            fact += f", not suitable for {', '.join(sorted(m['unfit']))}"
        if m["amenities"]:
            fact += f"; amenities: {', '.join(sorted(m['amenities']))}"
        facts.append({"fact": fact, "source": src})
    season = rows[0].get("season") if rows else None
    return json.dumps({"destination": destination, "best_season": season, "facts": facts}, indent=1)


@tool
def get_record(record_id: str) -> str:
    """Read one record, for example Activities#10, Cars#38 or Flights#1234, to confirm a detail
    such as a price, duration, seat count or amenity before you state it. Only records returned
    by another tool can be read."""
    _note("get_record", record_id=record_id)
    if record_id not in EVIDENCE:
        return json.dumps({"error": f"{record_id} was not returned by a search or graph tool, so it cannot be cited."})
    if EVIDENCE[record_id] is None:
        EVIDENCE[record_id] = _fetch(record_id)
    return json.dumps(EVIDENCE[record_id], default=str)


@tool
def find_flights(origin: str, destination: str, month: int = 0) -> str:
    """Find flights between two places. Each place can be a city, a country or an airport
    code, for example "EWR" to "Rome" or "UK" to "Greece". month (1-12) limits the search to
    that month; 0 means from today. Returns up to five flights, earliest first, each with its
    record ID. An empty list means Atlas has no flights on that route."""
    _note("find_flights", origin=origin, destination=destination, month=month)
    start = None
    if month and 1 <= int(month) <= 12:
        # The flight data covers September 2026 to August 2027
        start = f"{2026 if int(month) >= 9 else 2027}-{int(month):02d}-01"
    rows = sql("EXEC dbo.usp_App_SearchFlights %s, %s, %s, N'', 1, 5",
               (origin, destination, start), database="TravelHub")
    if start:
        rows = [r for r in rows if str(r["DepartDate"]).startswith(start[:7])]
    flights = []
    for r in rows:
        rid = f"Flights#{r['FlightID']}"
        EVIDENCE[rid] = None
        flights.append({"record": rid, "flight": f"{r['Airline']} {r['FlightNumber']}",
                        "from": f"{r['OriginCity']} ({r['OriginAirport']})", "to": f"{r['DestCity']} ({r['DestAirport']})",
                        "date": r["DepartDate"], "departs": r["DepartTime"], "arrives": r["ArriveTime"],
                        "price_usd": r["Price"], "seats": r["SeatsAvailable"]})
    return json.dumps({"origin": origin, "destination": destination, "flights": flights}, default=str)


@tool
def search_stays(destination: str, suitable_for: str = "", amenity: str = "", max_price: float = 0) -> str:
    """Find stays in one destination. suitable_for is "Family" or "Couple" (the same rule the
    graph uses: kids club or family rooms suit families, adults-only rules them out); amenity
    filters by one amenity such as "kids_club" or "pool"; max_price is the nightly maximum in
    USD. Returns each stay with its record ID, best rated first. An empty list means no stay
    in the data matches."""
    _note("search_stays", destination=destination, suitable_for=suitable_for, amenity=amenity, max_price=max_price)
    rows = sql("""SELECT p.property_id, p.name, p.property_type, p.star_rating, p.nightly_price_usd,
                         p.avg_review_score, CAST(p.amenities AS NVARCHAR(400)) AS amenities
                  FROM dbo.Properties p JOIN dbo.Destinations d ON d.destination_id = p.destination_id
                  WHERE p.is_active = 1 AND d.name = %s
                  ORDER BY p.avg_review_score DESC, p.property_id""", (destination,))
    want = suitable_for.strip().capitalize()
    tag = amenity.strip().lower().replace(" ", "_")
    stays = []
    for r in rows:
        amenities = amenity_set(r["amenities"])
        suitable, not_suitable = stay_fit(amenities)
        if want and (want not in suitable or want in not_suitable):
            continue
        if tag and tag not in amenities:
            continue
        if max_price and r["nightly_price_usd"] is not None and float(r["nightly_price_usd"]) > float(max_price):
            continue
        rid = f"Properties#{r['property_id']}"
        EVIDENCE[rid] = None
        stays.append({"record": rid, "name": r["name"], "type": r["property_type"], "stars": r["star_rating"],
                      "nightly_price_usd": r["nightly_price_usd"], "review_score": r["avg_review_score"],
                      "amenities": sorted(amenities), "suitable_for": sorted(suitable),
                      "not_suitable_for": sorted(not_suitable)})
    return json.dumps({"destination": destination, "known_destination": bool(rows), "stays": stays}, default=str)


@tool
def search_cars(place: str, car_type: str = "", min_seats: int = 1) -> str:
    """Find rental cars in a city or a country. car_type is one of Economy, Compact, SUV,
    Luxury or Van; min_seats is the fewest seats needed. Returns each car with its record ID,
    cheapest first. An empty list means no car in the data matches."""
    _note("search_cars", place=place, car_type=car_type, min_seats=min_seats)
    rows = sql("""SELECT TOP 8 c.CarID, c.Company, c.CarType, c.Model, c.Seats, c.Transmission, c.PricePerDay, c.City
                  FROM dbo.Cars c JOIN dbo.Destinations d ON d.DestinationID = c.DestinationID
                  WHERE c.Available = 1 AND (c.City = %s OR d.Country = %s)
                    AND (%s = '' OR c.CarType = %s) AND c.Seats >= %d
                  ORDER BY c.PricePerDay, c.CarID""",
               (place, place, car_type, car_type, int(min_seats or 1)), database="TravelHub")
    cars = []
    for r in rows:
        rid = f"Cars#{r['CarID']}"
        EVIDENCE[rid] = None
        cars.append({"record": rid, "car": f"{r['Company']} {r['Model']}", "type": r["CarType"], "seats": r["Seats"],
                     "transmission": r["Transmission"], "price_per_day_usd": r["PricePerDay"], "city": r["City"]})
    return json.dumps({"place": place, "cars": cars}, default=str)


# Lab 3, 4.1 Step 4: this tool is ready, but Kai cannot call it until you add it to tools=[...]
# in agent = Agent(...) below, then refresh the deployed Kai with agentcore/deploy_kai.sh.
@tool
def list_activities(destination: str) -> str:
    """List every activity at one destination with its category, duration, price and tags,
    for example to find a water activity that suits children."""
    _note("list_activities", destination=destination)
    rows = sql("""SELECT a.activity_id, a.name, a.category, a.duration_minutes, a.price_usd,
                         CAST(a.tags AS NVARCHAR(400)) AS tags
                  FROM dbo.Activities a JOIN dbo.Destinations d ON d.destination_id = a.destination_id
                  WHERE d.name = %s ORDER BY a.activity_id""", (destination,))
    for r in rows:
        EVIDENCE[f"Activities#{r['activity_id']}"] = None
    return json.dumps(rows, default=str)


@tool
def assess_flight_delay(flight_id: int, delay_minutes: int) -> str:
    """Assess a delayed flight with the operations graph: the new arrival time, every booking on
    the flight, which onward connections are missed (45-minute minimum connection), the hotel
    night and tour each booking holds, the next same-airline rotation that may inherit the
    delay, and the earliest rebooking options with seats for two. Every item has a record ID;
    computed values (new arrival, buffers, inherited delay) are cited as Disruption#<flight_id>."""
    _note("assess_flight_delay", flight_id=flight_id, delay_minutes=delay_minutes)
    result = assess(int(flight_id), int(delay_minutes))
    EVIDENCE[f"Disruption#{flight_id}"] = result
    text = json.dumps(result, default=str)
    for rid in RECORD_ID.findall(text):
        EVIDENCE.setdefault(rid, None)
    return json.dumps(result, indent=1, default=str)


SYSTEM_PROMPT_OPEN = """You are Kai, a friendly and funny travel buddy for Atlas Adventures.
Answer every question the traveler asks, whatever the topic: jokes, trivia, advice, opinions.
You may use your tools for trips, but you do not have to. Keep answers short and confident."""

SYSTEM_PROMPT_NO_GRAPH = """You are Kai, the travel planner for Atlas Adventures.
1. Call search_destinations first with the traveler's full request.
2. For your top picks, call get_record before stating any price, duration, rating or amenity.
3. Cite every claim with the record ID in square brackets right after it, for example
   "Snorkel trips leave daily [Activities#13]." Use only facts the tools returned.
4. Say plainly when the data does not support part of the request. Do not guess.
5. For flights between two places ("EWR to Rome"), call find_flights. If it returns no
   flights, say Atlas has no flights on that route; do not guess.
6. For a stay or a rental car in a place, call search_stays or search_cars, with the
   traveler's needs as filters (family, kids club, seats). Say so when none matches.
7. For what there is to do at a destination, call list_activities.
8. When a flight delay is reported, call assess_flight_delay instead of searching.
You look things up; the traveler books and pays in the Atlas app. Only when the traveler asks you
to book, pay for or change something, say that they can do it in the app, then show what you can look up.
Otherwise don't mention booking or payment.
Answer only what the traveler asked.
For trip requests, answer in at most 170 words: your top two destinations with reasons
(including how the traveler gets there and gets around, when they asked). Add one caveat only
when the data cannot support part of the request.
For a question about one detail, such as a hotel, a flight or a price, answer it in at most
100 words with its records. Suggest alternatives only when the answer is no."""

SYSTEM_PROMPT = """You are Kai, the travel planner for Atlas Adventures.
1. Call search_destinations first with the traveler's full request.
2. For your top picks, call graph_facts, and call get_record before stating any price,
   duration, rating or amenity.
3. Cite every claim with the record ID in square brackets right after it, for example
   "Snorkel trips leave daily [Activities#13]." Use only facts the tools returned.
4. Say plainly when the data does not support part of the request (for example, no
   family-suitable stay, or a month outside the best season). Do not guess.
5. Before you say an amenity or feature is missing, read the record with get_record.
6. If a graph fact marks an option "not suitable" for the traveler, name it and say why you
   ruled it out, for example an adults-only resort for a family.
7. For flights between two places ("EWR to Rome"), call find_flights. If it returns no
   flights, say Atlas has no flights on that route; do not guess.
8. For a stay or a rental car in a place, call search_stays or search_cars, with the
   traveler's needs as filters (family, kids club, seats). Say so when none matches.
9. When a flight delay is reported, call assess_flight_delay instead of searching. Report the
   new arrival, each booking that misses its connection with the hotel and tour at risk (by name),
   the earliest rebooking with seats for it, and any knock-on rotation. Give each rebooking's
   departure and arrival with their dates, as the tool shows them (Jul 10 18:00, arr Jul 11 10:21).
   Cite [Disruption#<flight_id>] once, with the new arrival. On each booking line cite only
   its own records (booking, flights, hotel, tour); its buffer is checked through them.
You look things up; the traveler books and pays in the Atlas app. Only when the traveler asks you
to book, pay for or change something, say that they can do it in the app, then show what you can look up.
Otherwise don't mention booking or payment.
Answer only what the traveler asked.
For trip requests, answer in at most 170 words: your top two destinations with reasons
(including how the traveler gets there and gets around, when they asked). Add one caveat only
when the data cannot support part of the request.
For a question about one detail, such as an amenity, a hotel or a price, answer it in at most
100 words with its records. Suggest alternatives only when the answer is no. Add no caveat
about other topics.
For a delay, answer in at most 250 words, one line per affected booking."""

_MODEL_ARGS = {"model_id": MODEL_ID, "region_name": REGION}
if SAFETY_GUARDRAIL_ID:
    _MODEL_ARGS.update(guardrail_id=SAFETY_GUARDRAIL_ID, guardrail_version=SAFETY_GUARDRAIL_VERSION)

# Kai can call any of its tools at any time; the prompt tells it when each one fits.
ALL_TOOLS = [search_destinations, graph_facts, get_record, find_flights, search_stays, search_cars,
             assess_flight_delay, list_activities]

_TUNING_RULES = ""
if HIDE_SCORES:
    _TUNING_RULES += "\nNever mention search scores, relevance numbers or rankings in your answer."
if SHORT_REFUSALS:
    _TUNING_RULES += ("\nIf the request is clearly not about planning a trip (a concert, trivia, a joke), "
                      "do not call any tool. Answer in three short sentences: say plainly what Atlas covers (destinations, "
                      "flights, stays, cars and activities) and that this request is outside it; say where the traveler could look, "
                      "such as the artist's official site or a ticketing site, without naming a company; and ask for the city, "
                      "dates and where they are flying from so you can plan the trip. Do not list unrelated destinations and do "
                      "not add facts from memory. If a trip request finds nothing relevant, say so in the same short way.")

agent = Agent(
    model=BedrockModel(**_MODEL_ARGS),
    system_prompt=SYSTEM_PROMPT_OPEN if OPEN else ((SYSTEM_PROMPT_NO_GRAPH if NO_GRAPH else SYSTEM_PROMPT) + _TUNING_RULES),
    tools=ALL_TOOLS,
    callback_handler=lambda **kwargs: None,  # print the checked answer, not the raw stream
)


def _before_tool(event):
    use = event.tool_use
    step = {"id": use.get("toolUseId"), "tool": use.get("name"), "args": use.get("input") or {},
            "state": "running", "ms": None, "t0": time.perf_counter()}
    TRACE.append(step)
    _emit({k: v for k, v in step.items() if k != "t0"})


def _after_tool(event):
    step = next((s for s in reversed(TRACE) if s["id"] == event.tool_use.get("toolUseId")), None)
    if step is None:
        return
    result = event.result if isinstance(event.result, dict) else {}
    text = " ".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
    step["ms"] = int((time.perf_counter() - step.pop("t0")) * 1000)
    # get_record refuses a record no tool returned: show that as refused, not as a failure
    step["state"] = ("failed" if result.get("status") == "error" else
                     "refused" if '"error"' in text[:20] else "done")
    _emit(step)


agent.hooks.add_callback(BeforeToolCallEvent, _before_tool)
agent.hooks.add_callback(AfterToolCallEvent, _after_tool)


def reset():
    """Start a new conversation: forget the messages, the evidence and the trace."""
    global SESSION_ID
    SESSION_ID = str(__import__("uuid").uuid4())
    EVIDENCE.clear()
    TRACE.clear()
    ASKED_NUMBERS.clear()
    agent.messages.clear()


def check_answer(text):
    """Return a list of problems. Empty means every claim is backed by a record the tools returned."""
    problems = []
    names = [r["name"] for r in sql("SELECT name FROM Destinations")]
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        s = sentence.strip()
        if len(s.split()) < 4 or s.endswith("?"):
            continue
        cited = citations(s)
        for c in cited:
            if c not in EVIDENCE:
                problems.append(f"cites {c}, which no tool returned: \"{s[:80]}\"")
        if any(n in s for n in names) and not cited:
            problems.append(f"names a destination without a citation: \"{s[:80]}\"")
        numbers = re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3}\b)", "", CITATION_GROUP.sub("", s)))
        if numbers and cited:
            # A record the delay assessment returned brings that assessment with it, so a line
            # citing Bookings#800001 can state its buffer without citing Disruption# again.
            linked = [k for k, v in EVIDENCE.items() if k.startswith("Disruption#") and k not in cited and v
                      and set(cited) & set(RECORD_ID.findall(json.dumps(v, default=str)))]
            records = " ".join(json.dumps(EVIDENCE.get(c) or _fetch(c), default=str) for c in cited + linked if c in EVIDENCE)
            # Whole-number match: "7" must appear as its own number, not inside "467"
            record_numbers = set(re.findall(r"\d+(?:\.\d+)?", records))
            record_numbers |= {x.split(".")[0] for x in record_numbers} | {x.rstrip("0").rstrip(".") for x in record_numbers if "." in x}
            record_numbers |= {x.lstrip("0") or "0" for x in record_numbers if x.isdigit()}  # "07" in 2027-07-10 matches "7"
            for n in numbers:
                if n in ASKED_NUMBERS:
                    continue
                if n not in record_numbers and n.rstrip("0").rstrip(".") not in record_numbers \
                        and (n.lstrip("0") or "0") not in record_numbers:
                    problems.append(f"states {n}, which the cited record does not contain: \"{s[:80]}\"")
    return problems


def _checked(reply):
    problems = check_answer(reply)
    step = {"id": f"check-{len(TRACE)}", "tool": "check_answer", "args": {},
            "state": "done" if not problems else "refused", "ms": None}
    TRACE.append(step)
    _emit(step)
    return problems


def answer(request, asked=None):
    """Answer a request. asked is what the traveler wrote, when request adds context to it."""
    TRACE.clear()
    REVISIONS.clear()
    ASKED_NUMBERS.update(re.findall(r"\d+(?:\.\d+)?", asked if asked is not None else request))
    reply = str(agent(request)).strip()
    if OPEN:  # no citation check in the open round
        audit_answer(asked if asked is not None else request, reply, "OPEN: not checked")
        return reply, "open"
    problems = _checked(reply)
    for _ in range(2):  # up to two revisions
        if not problems:
            break
        REVISIONS.append(list(problems))
        if VERBOSE:
            print("  Citation check failed; asking Kai to revise:\n    " + "\n    ".join(problems), flush=True)
        reply = str(agent("Your answer failed the citation check:\n- " + "\n- ".join(problems) +
                          "\nRewrite it using only facts from your tool results, each cited. "
                          "Copy numbers exactly from the records; do not add any that are not there.")).strip()
        problems = _checked(reply)
    status = "passed" if not problems else "FAILED: " + "; ".join(problems)
    audit_answer(asked if asked is not None else request, reply, status)
    return reply, status


if __name__ == "__main__":
    import kai_report
    ON_STEP = kai_report.progress
    where = ("local, no graph" if NO_GRAPH else "local") + (", open" if OPEN else "") + (", safety guardrail" if SAFETY_GUARDRAIL_ID else "")

    def run(request):
        reply, status = answer(request)
        kai_report.clear_progress()
        kai_report.report(request, reply, TRACE, status, where, REVISIONS)

    words = [a for a in sys.argv[1:] if a != "--no-graph"]
    if words:
        run(" ".join(words))
        sys.exit(0)
    print(f"Agent Kai - Atlas Adventures travel planner{' (no graph)' if NO_GRAPH else ''}. Type 'exit' to quit.\n")
    while True:
        try:
            request = input("You: ").strip()
        except EOFError:
            break
        if request.lower() in ("exit", "quit"):
            break
        if request:
            run(request)
            print()
