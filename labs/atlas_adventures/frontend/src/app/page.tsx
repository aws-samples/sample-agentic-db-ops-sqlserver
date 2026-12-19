"use client";

import { useState, useRef, useEffect, type ReactNode } from "react";
import { Send, Sparkles, Loader2, Search, Plane, Hotel, MapPin, Ticket, Calendar, Star, Clock, Briefcase, Trash2, Plus, Car, RotateCcw, ShieldAlert, Info, ClipboardList } from "lucide-react";
import Header from "./components/Header";
import Scene, { sceneFor } from "./components/Scene";
import { consoleHeaders, ensureConsoleSession } from "./components/consoleToken";

// One tool call (or citation check) Kai made while answering.
interface KaiStep {
  id: string;
  tool: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  args: Record<string, any>;
  state: "running" | "done" | "failed" | "refused";
  ms: number | null;
}

// A Kai that runs kai_layers.py (Pattern 3) also returns its checked claims, the trip plan and
// what the input guardrail blocked. An older Kai returns only the answer text.
interface Claim { text: string; sources: string[]; grounding?: number | null; }
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type TripPlanData = Record<string, any>;

interface Message {
  role: "user" | "assistant";
  content: string;
  steps?: KaiStep[];
  check?: string | null;
  suggestions?: string[];
  claims?: Claim[];
  plan?: TripPlanData;
  blocked?: string | null;
  packages?: PackagesResult;
  chips?: string[];  // quick replies under a Kai question (Pattern 4 intent flow)
  contract?: KaiContract;
}

// Pattern 4: Kai's ranked packages for the saved trip request (kai_packages.py, ask_kai.build()).
interface PackageRow { need: string; status: "yes" | "no" | "?"; shows: string; cite: string; }
interface KaiPackage { rank: number; destination: string; stay: string; stay_record: string; flight: string; flight_record: string | null;
  price_usd: number; summary: string; rows: PackageRow[]; fits: number; unknown: number; needs: number; }
interface PackagesResult { request_id: number; request: string; packages: KaiPackage[]; ruled_out: { destination: string; why: string }[];
  check: { passed: boolean; citations: number; problems: string[] }; heading?: string; }

// Pattern 4 intent mapping (kai_intent.py, the steps of prepare_request.py): Kai asks before it searches,
// then shows the contract. "Search now" saves the request and starts the packages for it. "Edit" re-asks
// one question, or adds to the request, and redrafts the contract.
interface KaiContract { draft_id: string; fields: Record<string, string>; }
interface IntentState { stage: "request" | "answering" | "contract" | "pick" | "adding"; intentId?: string; questions: string[];
  warnings: string[]; answers: string[]; draftId?: string;
  options?: string[][]; topics?: string[];   // quick answers and a short topic for each question
  editIndex?: number;                        // "Edit": the one question being asked again
  extra?: string[];                          // "Edit" > "Add something to my trip"
  edited?: boolean; }                        // the warnings were shown already
const TYPE_OWN = "Type my own";
const ADD_MORE = "Add something to my trip";
const pickLabel = (it: IntentState, i: number) => {
  const topic = it.topics?.[i] || (it.questions[i].length > 32 ? `${it.questions[i].slice(0, 30).trim()}\u2026` : it.questions[i]);
  return `${topic}: ${it.answers[i] || "no answer"}`;
};
const CONTRACT_ROWS: [string, string][] = [["where", "Where"], ["when", "When"], ["who", "Who"], ["must", "Must have"], ["want", "Nice to have"]];
const BOB_TRIP = "Family beach trip in Europe in July, flying direct from London. Thinking Barcelna, Lisbon or a Greek island. "
  + "We'd love an oceanfront balcony, shallow water safe for our toddler, and a place within a 10-minute walk "
  + "of the beach. Under $250 a night with 2+ bedrooms. Our dog comes too, so ideally near a dog-friendly beach cafe.";
const USE_SAVED = "Open Search history";
// A Pattern 4 job the page is polling (kept in sessionStorage, so a reload picks it up again)
interface P4Job { kind: "packages" | "clarify" | "contract"; job_id: string; it?: IntentState; }
const P4_LABEL: Record<P4Job["kind"], string> = { packages: "Kai is building your packages", clarify: "Kai is reading your request",
  contract: "Kai is writing down your trip" };

interface KaiReply { message: string; steps?: KaiStep[]; check?: string | null; suggestions?: string[]; claims?: Claim[]; plan?: TripPlanData; blocked?: string | null; }

const newConversationId = () =>
  (typeof crypto !== "undefined" && "randomUUID" in crypto) ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}-atlas`;

// Airports Atlas flies to, for the From and To dropdowns (Kyoto uses Osaka Kansai,
// Machu Picchu uses Cusco). Picking "London (LHR)" searches for LHR.
const AIRPORTS: [string, string][] = [
  ["Amsterdam", "AMS"], ["Bali", "DPS"], ["Bangkok", "BKK"], ["Barcelona", "BCN"], ["Cancun", "CUN"],
  ["Cape Town", "CPT"], ["Costa Rica", "SJO"], ["Dubai", "DXB"], ["Fiji", "NAN"], ["Hawaii", "HNL"],
  ["Istanbul", "IST"], ["Kyoto", "KIX"], ["Lisbon", "LIS"], ["London", "LHR"], ["London", "LGW"],
  ["Machu Picchu", "CUZ"], ["Maldives", "MLE"], ["Marrakech", "RAK"], ["New York", "JFK"], ["New York", "EWR"],
  ["Paris", "CDG"], ["Phuket", "HKT"], ["Prague", "PRG"], ["Queenstown", "ZQN"], ["Reykjavik", "KEF"],
  ["Rio de Janeiro", "GIG"], ["Rome", "FCO"], ["Santorini", "JTR"], ["Singapore", "SIN"], ["Sydney", "SYD"],
  ["Tokyo", "HND"], ["Tokyo", "NRT"], ["Zanzibar", "ZNZ"],
];
const airportOrText = (v: string) => (v.match(/\(([A-Z]{3})\)\s*$/)?.[1] ?? v);

// Saved searches for the other tabs. Each fills every field the tab needs (dates included),
// and each one returns results in the lab data.
type SavedFill = { label: string; set: Record<string, string | number> };
const SAVED_BY_TAB: Record<"Flights" | "Hotels" | "Activities" | "Cars", SavedFill[]> = {
  Flights: [
    { label: "London to Santorini, July", set: { from: "London (LHR)", to: "Santorini (JTR)", date: "2027-07-10", trip: "oneway" } },
    { label: "London to Lisbon, July", set: { from: "London (LHR)", to: "Lisbon (LIS)", date: "2027-07-09", trip: "oneway" } },
    { label: "Newark to Rome, March", set: { from: "New York (EWR)", to: "Rome (FCO)", date: "2027-03-01", trip: "oneway" } },
    { label: "Sydney to Japan, round trip", set: { from: "Sydney (SYD)", to: "Japan", date: "2027-01-15", ret: "2027-01-25", trip: "round" } },
    { label: "Bali to Tokyo, February", set: { from: "Bali (DPS)", to: "Tokyo (HND)", date: "2027-02-10", trip: "oneway" } },
  ],
  Hotels: [
    { label: "Santorini, a week in July", set: { dest: "Santorini", in: "2027-07-14", out: "2027-07-21" } },
    { label: "Bali, 5 nights in July", set: { dest: "Bali", in: "2027-07-10", out: "2027-07-15" } },
    { label: "Tokyo, 3 nights in April", set: { dest: "Tokyo", in: "2027-04-05", out: "2027-04-08" } },
    { label: "Rome, a weekend in May", set: { dest: "Rome", in: "2027-05-14", out: "2027-05-16" } },
    { label: "Beachfront, a week in June", set: { dest: "beachfront", in: "2027-06-01", out: "2027-06-08" } },
  ],
  Activities: [
    { label: "Sailing", set: { q: "sailing" } },
    { label: "Snorkeling", set: { q: "snorkeling" } },
    { label: "Diving", set: { q: "diving" } },
    { label: "Cooking class", set: { q: "cooking class" } },
    { label: "Wine tasting", set: { q: "wine tasting" } },
    { label: "Northern lights", set: { q: "northern lights" } },
  ],
  Cars: [
    { label: "SUV for 5 in Santorini", set: { loc: "Santorini", type: "SUV", seats: 5 } },
    { label: "SUV for 5 in Lisbon", set: { loc: "Lisbon", type: "SUV", seats: 5 } },
    { label: "SUV for 5 in Bali", set: { loc: "Bali", type: "SUV", seats: 5 } },
    { label: "Economy in London", set: { loc: "London", type: "Economy", seats: 1 } },
    { label: "Van for 7 in Cape Town", set: { loc: "Cape Town", type: "Van", seats: 7 } },
    { label: "Luxury in Rome", set: { loc: "Rome", type: "Luxury", seats: 1 } },
  ],
};

// Destination searches to try: misspellings show fuzzy search, plain words full-text,
// and "somewhere warm to learn to ride waves" shows meaning (vector) search alone
// Destinations saved searches, in two rows. "Bob's trip" is the Pattern 4b lab, one search per
// repair (fuzzy, full-text, vector, then a data gap). "More to try" shows what each search can and
// cannot find: misspellings (fuzzy), exact words (full-text), meaning (vector), and a false match.
const SAVED_SEARCH_ROWS: { label: string; searches: string[] }[] = [
  { label: "Bob's trip", searches: ["barcelna", "beaches", "beachfront", "beachfront oceanfront", "shallow water safe for toddlers"] },
  // "More to try", one group per search that finds them
  { label: "Fuzzy: typos", searches: ["santorni", "safary", "hikng in the mountains"] },
  { label: "Full-text: exact words", searches: ["temples and markets", "tapas and gothic quarter", "northern lights", "dog friendly"] },
  { label: "Meaning: same idea, other words", searches: ["places where i can surf", "somewhere warm to learn to ride waves", "beach in europe for the kids"] },
];

// Kai checks its answer with check_answer (citations, agent_kai.py) or check_claims (claims, kai_layers.py).
const isCheck = (tool: string) => tool === "check_answer" || tool === "check_claims";

function stepLabel(s: KaiStep): string {
  const a = s.args || {};
  switch (s.tool) {
    case "search_destinations": return "Search destinations";
    case "graph_facts": return `Graph facts${a.destination ? ` \u00b7 ${a.destination}` : ""}`;
    case "get_record": return `Read ${a.record_id ?? "record"}`;
    case "assess_flight_delay": return `Assess delay${a.flight_id ? ` \u00b7 flight ${a.flight_id}` : ""}`;
    case "find_flights": return `Find flights${a.origin ? ` \u00b7 ${a.origin} \u2192 ${a.destination ?? ""}` : ""}`;
    case "search_stays": return `Search stays${a.destination ? ` \u00b7 ${a.destination}` : ""}`;
    case "search_cars": return `Search cars${a.place ? ` \u00b7 ${a.place}` : ""}`;
    case "list_activities": return `List activities${a.destination ? ` \u00b7 ${a.destination}` : ""}`;
    case "update_trip_plan": return "Update trip plan";
    case "price_trip": return `Price the trip${a.nights ? ` \u00b7 ${a.nights} nights` : ""}`;
    case "check_answer": return "Citation check";
    case "check_claims": return "Claim check";
    default: return s.tool.replace(/_/g, " ");
  }
}

function stepWorking(s?: KaiStep): string {
  if (!s) return "Kai is reading your request";
  if (s.state !== "running") return isCheck(s.tool) && s.state === "refused" ? "Kai is revising the answer" : "Kai is writing the answer";
  return ({ search_destinations: "Searching destinations", graph_facts: "Reading the travel graph",
    get_record: "Checking a record", assess_flight_delay: "Assessing the delay", find_flights: "Finding flights",
    search_stays: "Searching stays", search_cars: "Searching cars", list_activities: "Listing activities",
    update_trip_plan: "Updating your trip plan", price_trip: "Pricing your trip" } as Record<string, string>)[s.tool] ?? "Working";
}


// Kai's answers are light markdown: **bold**, paragraphs, "- " bullets, and citations such as
// [Activities#10], [Properties#11; Properties#12] or [Flights#1 + Flights#2]. Render them as React elements (no raw HTML).
const CITE = /\[((?:TravelHub\.)?[A-Za-z]+#\d+(?:\s*[;,+]\s*(?:TravelHub\.)?[A-Za-z]+#\d+)*)\]/g;

function inline(text: string, key: string, onCite?: (id: string) => void): ReactNode[] {
  const out: ReactNode[] = [];
  text.split(/(\*\*[^*]+\*\*)/g).forEach((part, i) => {
    const bold = part.startsWith("**") && part.endsWith("**") && part.length > 4;
    const body = bold ? part.slice(2, -2) : part;
    const pieces: ReactNode[] = [];
    let last = 0;
    for (const m of body.matchAll(CITE)) {
      pieces.push(body.slice(last, m.index));
      m[1].split(/\s*[;,+]\s*/).forEach(id => pieces.push(
        <button type="button" key={`${key}-${i}-${m.index}-${id}`} title={`Open ${id}`} onClick={() => onCite?.(id)}
          className="inline-block align-middle ml-1 px-1.5 py-px rounded-md bg-white border border-slate-200 text-[10px] font-medium text-slate-500 whitespace-nowrap hover:border-indigo-400 hover:text-indigo-700">
          {id.replace("TravelHub.", "").replace("#", " ")}
        </button>));
      last = (m.index ?? 0) + m[0].length;
    }
    pieces.push(body.slice(last));
    out.push(bold ? <strong key={`${key}-${i}`} className="font-semibold text-slate-900">{pieces}</strong> : <span key={`${key}-${i}`}>{pieces}</span>);
  });
  return out;
}

function KaiText({ text, onCite }: { text: string; onCite?: (id: string) => void }) {
  const blocks = text.trim().split(/\n\s*\n/);
  return (
    <div className="space-y-2">
      {blocks.map((block, b) => {
        const lines = block.split("\n").filter(l => l.trim());
        if (lines.length && lines.every(l => /^\s*[-*\u2022]\s+/.test(l))) {
          return <ul key={b} className="list-disc pl-5 space-y-1">{lines.map((l, i) => <li key={i}>{inline(l.replace(/^\s*[-*\u2022]\s+/, ""), `${b}-${i}`, onCite)}</li>)}</ul>;
        }
        return <p key={b}>{lines.map((l, i) => <span key={i}>{i > 0 && <br />}{inline(l, `${b}-${i}`, onCite)}</span>)}</p>;
      })}
    </div>
  );
}

// One chip per tool call. Repeated citation checks become one chip that says how often Kai revised.
function mergeChecks(steps: KaiStep[]): KaiStep[] {
  const checks = steps.filter(s => isCheck(s.tool));
  if (checks.length <= 1) return steps;
  const revised = checks.filter(s => s.state === "refused").length;
  const last = checks[checks.length - 1];
  const merged: KaiStep = { ...last, id: "check-merged", args: { revised } };
  return [...steps.filter(s => !isCheck(s.tool)), merged];
}

// ---- Trip packages: Kai's answer as storefront cards, built from the records it cites ----
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Rec = Record<string, any>;
const recCache = new Map<string, Promise<Rec | null>>();
function fetchRecord(id: string): Promise<Rec | null> {
  if (!recCache.has(id)) {
    recCache.set(id, fetch(`/app/api/record/${encodeURIComponent(id)}`, { headers: consoleHeaders(), credentials: "same-origin" })
      .then(r => (r.ok ? r.json() : null)).then(j => (j?.fields ?? null)).catch(() => null));
  }
  return recCache.get(id)!;
}
const CITE_ID = /(?:TravelHub\.)?[A-Za-z]+#\d+/g;
type Section = { text: string; ids: string[]; dest?: string };
function sections(text: string): { cards: Section[]; caveats: string[]; other: string[] } {
  const cards: Section[] = [], caveats: string[] = [], other: string[] = [];
  for (const raw of text.trim().split(/\n\s*\n/)) {
    const t = raw.trim(); if (!t) continue;
    const ids = Array.from(new Set(t.match(CITE_ID) ?? []));
    const dest = ids.find(i => i.startsWith("Destinations#"));
    if (/^\**\s*caveat/i.test(t)) caveats.push(t);
    else if (dest && /^(\d+\.\s*|\*\*)/.test(t)) cards.push({ text: t, ids, dest });
    else other.push(t);
  }
  return { cards, caveats, other };
}
const money = (v: unknown, suffix = "") => (v == null || v === "" ? "" : `$${Number(v).toLocaleString("en-US", { maximumFractionDigits: 2 })}${suffix}`);

function Row({ icon, title, sub, price, ruled }: { icon: ReactNode; title: string; sub?: string; price?: string; ruled?: boolean }) {
  return (
    <div className={`flex items-center gap-3 py-2 ${ruled ? "opacity-80" : ""}`}>
      <span className={`w-8 h-8 rounded-lg flex items-center justify-center shrink-0 ${ruled ? "bg-red-50 text-red-500" : "bg-indigo-50 text-indigo-600"}`}>{icon}</span>
      <div className="flex-1 min-w-0">
        <div className={`text-sm font-medium truncate ${ruled ? "line-through text-slate-500" : "text-slate-900"}`}>{title}</div>
        {sub && <div className={`text-xs truncate ${ruled ? "text-red-600" : "text-slate-500"}`}>{sub}</div>}
      </div>
      {price && <div className="text-sm font-semibold text-slate-900 whitespace-nowrap">{price}</div>}
    </div>
  );
}

type BookItem = { type: "Flights" | "Hotels" | "Activities" | "Cars"; data: Rec };
function TripCard({ sec, rank, onCite, onBook }: { sec: Section; rank: number; onCite?: (id: string) => void; onBook?: (items: BookItem[]) => void }) {
  const [recs, setRecs] = useState<Record<string, Rec | null>>({});
  const [open, setOpen] = useState(false);
  const [booked, setBooked] = useState(false);
  useEffect(() => {
    let live = true;
    Promise.all(sec.ids.map(id => fetchRecord(id).then(r => [id, r] as const))).then(pairs => { if (live) setRecs(Object.fromEntries(pairs)); });
    return () => { live = false; };
  }, [sec.ids]);
  const of = (t: string) => sec.ids.filter(i => i.split("#")[0].replace("TravelHub.", "") === t).map(i => [i, recs[i]] as const).filter(([, r]) => r);
  const d = recs[sec.dest!];
  const name = d?.name ?? sec.text.replace(/^\d+\.\s*|\*\*/g, "").split(/[\s—–:-]/)[0];
  const flights = of("Flights"), stays = of("Properties"), cars = of("Cars"), acts = of("Activities");
  const amen = (r: Rec | null) => { try { return Object.entries(JSON.parse(r?.amenities || "{}")).filter(([, v]) => v === true || v === 1).map(([k]) => k); } catch { return []; } };
  const goodStays = stays.filter(([, r]) => !amen(r).includes("adults_only")), ruled = stays.filter(([, r]) => amen(r).includes("adults_only"));
  const fromPrice = flights.map(([, r]) => Number(r!.Price)).filter(n => n > 0).sort((a, b) => a - b)[0];
  return (
    <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
      <div className="px-4 pt-3 pb-2 flex items-start justify-between gap-3 border-b border-slate-100">
        <div className="flex items-center gap-3">
        <Scene kind={sceneFor(name, d?.climate, sec.text)} seed={name} className="w-24 rounded-lg" />
        <div>
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-slate-400">{rank}</span>
            <h4 className="text-base font-bold text-slate-900">{name}</h4>
            {rank === 1 && <span className="text-[10px] font-semibold uppercase tracking-wide bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded-full">Best match</span>}
          </div>
          {d && <div className="text-xs text-slate-500 mt-0.5">Best season: {d.best_season}{d.climate ? ` \u00b7 ${d.climate}` : ""}</div>}
        </div>
        </div>
        {fromPrice ? <div className="text-right"><div className="text-[10px] uppercase text-slate-400">Flights from</div><div className="text-lg font-bold text-indigo-700">{money(fromPrice)}</div></div> : null}
      </div>
      <div className="px-4 divide-y divide-slate-100">
        {flights.map(([id, r]) => <Row key={id} icon={<Plane className="w-4 h-4" />} title={`${r!.Airline} ${r!.FlightNumber}`} sub={`${r!.OriginCity} \u2192 ${r!.DestCity} \u00b7 ${r!.CabinClass} \u00b7 ${r!.SeatsAvailable} seats left`} price={money(r!.Price)} />)}
        {goodStays.map(([id, r]) => <Row key={id} icon={<Hotel className="w-4 h-4" />} title={r!.name} sub={`${r!.star_rating}\u2605 \u00b7 rated ${r!.avg_review_score}${amen(r).length ? ` \u00b7 ${amen(r).slice(0, 3).join(", ").replace(/_/g, " ")}` : ""}`} price={money(r!.nightly_price_usd, "/night")} />)}
        {cars.map(([id, r]) => <Row key={id} icon={<Car className="w-4 h-4" />} title={`${r!.Company} ${r!.Model}`} sub={`${r!.CarType} \u00b7 ${r!.Seats} seats \u00b7 ${r!.Transmission}`} price={money(r!.PricePerDay, "/day")} />)}
        {acts.map(([id, r]) => <Row key={id} icon={<Ticket className="w-4 h-4" />} title={r!.name} sub={`${r!.duration_minutes} min \u00b7 ${r!.difficulty}`} price={money(r!.price_usd)} />)}
        {ruled.map(([id, r]) => <Row key={id} ruled icon={<Hotel className="w-4 h-4" />} title={r!.name} sub="Ruled out: adults-only" />)}
      </div>
      <div className="flex items-center justify-between gap-2 px-4 py-2 border-t border-slate-100">
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
          className="text-sm font-medium text-indigo-700 hover:text-indigo-900">
          {open ? "\u25be Hide trip details" : "\u25b8 View trip details"}
        </button>
        {onBook && (flights.length + goodStays.length + cars.length + acts.length > 0) && (
          <button type="button" disabled={booked}
            onClick={() => {
              onBook([
                ...flights.map(([, r]) => ({ type: "Flights" as const, data: { airline: r!.Airline, flightNumber: r!.FlightNumber, origin: r!.OriginCity, destination: r!.DestCity, departDate: r!.DepartDate, price: Number(r!.Price) } })),
                ...goodStays.map(([, r]) => ({ type: "Hotels" as const, data: { name: r!.name, city: name, price: Number(r!.nightly_price_usd) } })),
                ...cars.map(([, r]) => ({ type: "Cars" as const, data: { type: r!.CarType, model: r!.Model, company: r!.Company, city: name, pricePerDay: Number(r!.PricePerDay) } })),
                ...acts.map(([, r]) => ({ type: "Activities" as const, data: { name: r!.name, city: name, price: Number(r!.price_usd) } })),
              ]);
              setBooked(true);
            }}
            className="px-4 py-1.5 rounded-full text-sm font-semibold text-white bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-600 hover:to-purple-700 disabled:from-emerald-500 disabled:to-emerald-600">
            {booked ? "\u2713 Added to Plan Trip" : "Book this trip"}
          </button>
        )}
      </div>
      {open && <div className="px-4 pb-3 text-sm text-slate-700"><KaiText text={sec.text} onCite={onCite} /></div>}
    </div>
  );
}

function KaiAnswer({ text, onCite, onBook }: { text: string; onCite?: (id: string) => void; onBook?: (items: BookItem[]) => void }) {
  const { cards, caveats, other } = sections(text);
  if (!cards.length) return <KaiText text={text} onCite={onCite} />;
  return (
    <div className="space-y-3">
      {other.map((t, i) => <KaiText key={`o${i}`} text={t} onCite={onCite} />)}
      {cards.map((c, i) => <TripCard key={(c.dest ?? "") + i} sec={c} rank={i + 1} onCite={onCite} onBook={onBook} />)}
      {caveats.map((t, i) => (
        <div key={`c${i}`} className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"><KaiText text={t} onCite={onCite} /></div>
      ))}
    </div>
  );
}

// ---- Pattern 3 Kai (kai_layers.py): checked claims, guardrail blocks and the trip plan ----
// Claims are grouped by the kind of record they cite. A claim with no source (where to look,
// what Kai can do next) is a note. Prices and names come from the claim text, and each claim
// keeps its citation chips, so the traveler can open the record behind it.
const CLAIM_GROUPS: Record<string, { title: string; icon: ReactNode }> = {
  Destinations: { title: "Destination", icon: <MapPin className="w-3.5 h-3.5" /> },
  Flights: { title: "Getting there", icon: <Plane className="w-3.5 h-3.5" /> },
  Properties: { title: "Stay", icon: <Hotel className="w-3.5 h-3.5" /> },
  Hotels: { title: "Stay", icon: <Hotel className="w-3.5 h-3.5" /> },
  Cars: { title: "Getting around", icon: <Car className="w-3.5 h-3.5" /> },
  Activities: { title: "Things to do", icon: <Ticket className="w-3.5 h-3.5" /> },
  Bookings: { title: "Your bookings", icon: <Briefcase className="w-3.5 h-3.5" /> },
  Disruption: { title: "The delay", icon: <Clock className="w-3.5 h-3.5" /> },
  Quote: { title: "Trip cost", icon: <Briefcase className="w-3.5 h-3.5" /> },
};
const CAVEAT = /^\s*(one\s+)?(caveat|note|heads[- ]up)\b|^\s*atlas (lists|has|holds) (no|only)/i;
const claimTable = (c: Claim) => (c.sources.find(x => x.startsWith("Quote#")) ?? c.sources[0] ?? "").split("#")[0].replace("TravelHub.", "");

function claimSummary(claims: Claim[]): string {
  const cited = claims.filter(c => c.sources.length);
  const scores = cited.map(c => c.grounding).filter((g): g is number => typeof g === "number");
  if (!cited.length) return "no facts stated without a record";
  const range = scores.length ? ` \u00b7 grounding ${Math.min(...scores).toFixed(2)}\u2013${Math.max(...scores).toFixed(2)}` : "";
  return `${cited.length} claim${cited.length > 1 ? "s" : ""} cite${cited.length > 1 ? "" : "s"} a record${range}`;
}

function ClaimLine({ c, onCite, k }: { c: Claim; onCite?: (id: string) => void; k: string }) {
  const text = c.text.replace(/\*\*/g, "") + (c.sources.length ? ` [${c.sources.join("; ")}]` : "");
  return <>{inline(text, k, onCite)}</>;
}

// Which destination a cited record belongs to: Properties and Activities carry destination_id;
// flights, cars and TravelHub hotels carry a city name.
function recordPlace(id: string, r: Rec | null | undefined): { destId?: string; city?: string } {
  const f = r ?? {};
  if (f.destination_id != null) return { destId: `Destinations#${f.destination_id}` };
  const city = f.DestCity ?? f.City;
  return city ? { city: String(city) } : {};
}

// Two or more destinations: one card per option, each holding that place's flight, stay, car and things to do.
// The same three rows on every option, read from the records it cites: flight, a stay that suits the
// travelers, and a car. A part Kai did not look up gets a button that asks for it.
function OptionRows({ ids, recs, place, onAsk }: { ids: string[]; recs: Record<string, Rec | null>; place: string; onAsk?: (q: string) => void }) {
  const of = (t: string) => ids.filter(i => i.split("#")[0] === t && recs[i]).map(i => recs[i]!);
  const adultsOnly = (r: Rec) => /adults_only"?\s*:\s*(true|1)/.test(String(r.amenities ?? ""));
  const f = of("Flights")[0];
  const stays = [...of("Properties"), ...of("Hotels")];
  const h = stays.find(r => !adultsOnly(r));
  const c = of("Cars")[0];
  const ask = (what: string, q: string) => onAsk
    ? <button type="button" onClick={() => onAsk(q)} className="text-xs font-medium text-indigo-600 hover:text-indigo-800">Ask Kai for {what} &rarr;</button>
    : <span className="text-xs text-slate-400">Not looked up</span>;
  const row = (icon: ReactNode, title: ReactNode, sub: string, price: string) => (
    <div className="flex items-center gap-2 py-1.5">
      <span className="text-indigo-500 shrink-0">{icon}</span>
      <div className="min-w-0 flex-1"><div className="text-sm font-medium text-slate-800 truncate">{title}</div>{sub && <div className="text-[11px] text-slate-500 truncate">{sub}</div>}</div>
      <span className="text-sm font-semibold text-slate-900 tabular-nums whitespace-nowrap">{price}</span>
    </div>
  );
  return (
    <div className="mt-2 pt-1 border-t border-slate-100 divide-y divide-slate-50">
      {f ? row(<Plane className="w-4 h-4" />, `${f.Airline} ${f.FlightNumber}`, `${f.OriginCity} \u2192 ${f.DestCity} \u00b7 ${String(f.DepartDate).slice(0, 10)}`, money(f.Price))
        : <div className="flex items-center gap-2 py-1.5"><Plane className="w-4 h-4 text-slate-300" /><span className="flex-1 text-sm text-slate-400">Flight</span>{ask("a flight", `Find a flight to ${place} for us`)}</div>}
      {h ? row(<Hotel className="w-4 h-4" />, h.name ?? h.HotelName, [h.star_rating ?? h.StarRating ? `${h.star_rating ?? h.StarRating}\u2605` : "", h.avg_review_score ? `rated ${h.avg_review_score}` : ""].filter(Boolean).join(" \u00b7 "), money(h.nightly_price_usd ?? h.PricePerNight, "/night"))
        : <div className="flex items-center gap-2 py-1.5"><Hotel className="w-4 h-4 text-slate-300" /><span className="flex-1 text-sm text-slate-400">Stay</span>{ask("a stay", `Find a family stay in ${place}`)}</div>}
      {c ? row(<Car className="w-4 h-4" />, `${c.Company} ${c.Model}`, `${c.CarType} \u00b7 ${c.Seats} seats`, money(c.PricePerDay, "/day"))
        : <div className="flex items-center gap-2 py-1.5"><Car className="w-4 h-4 text-slate-300" /><span className="flex-1 text-sm text-slate-400">Car</span>{ask("a car", `Find a rental car in ${place} for our gear`)}</div>}
    </div>
  );
}

function KaiOptions({ dests, rest, onCite, onAsk }: { dests: Claim[]; rest: Claim[]; onCite?: (id: string) => void; onAsk?: (q: string) => void }) {
  const ids = [...new Set([...dests, ...rest].flatMap(c => c.sources))];
  const key = ids.join(",");
  const [recs, setRecs] = useState<Record<string, Rec | null>>({});
  useEffect(() => {
    let live = true;
    Promise.all(ids.map(id => fetchRecord(id).then(r => [id, r] as const))).then(pairs => { if (live) setRecs(Object.fromEntries(pairs)); });
    return () => { live = false; };
  }, [key]);  // eslint-disable-line react-hooks/exhaustive-deps
  const opts = dests.map(d => {
    const id = d.sources.find(x => x.startsWith("Destinations#")) ?? d.sources[0];
    const name = String(recs[id]?.name ?? d.text.replace(/\*\*/g, "").split(/[\s,:]/)[0]);
    return { id, name, claim: d, items: [] as Claim[] };
  });
  const unplaced: Claim[] = [];
  rest.forEach(c => {
    const where = c.sources.map(x => recordPlace(x, recs[x]));
    const o = opts.find(o => where.some(w => w.destId === o.id || (w.city && w.city.toLowerCase() === o.name.toLowerCase())))
      ?? opts.find(o => c.text.toLowerCase().includes(o.name.toLowerCase()));
    if (o) o.items.push(c); else unplaced.push(c);
  });
  const order = ["Flights", "Properties", "Hotels", "Cars", "Activities", "TravelHub.Activities"];
  const rank = (c: Claim) => { const i = order.indexOf((c.sources[0] ?? "").split("#")[0]); return i < 0 ? 99 : i; };
  const iconOf = (c: Claim) => CLAIM_GROUPS[claimTable(c)]?.icon ?? <Info className="w-3.5 h-3.5" />;
  return (
    <div className="space-y-2">
      <div className="grid gap-2" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(230px, 1fr))" }}>
        {opts.map((o, n) => (
          <section key={o.id + n} className={`rounded-xl border bg-white px-3 py-2.5 ${n === 0 ? "border-indigo-300 ring-1 ring-indigo-100" : "border-slate-200"}`}>
            <div className="flex items-center justify-between gap-2">
              <h5 className="flex items-center gap-1.5 font-semibold text-slate-800"><MapPin className="w-4 h-4 text-indigo-500" />{o.name}</h5>
              <span className={`text-[10px] font-semibold uppercase tracking-wide rounded-full px-2 py-0.5 ${n === 0 ? "bg-indigo-600 text-white" : "bg-slate-100 text-slate-600"}`}>{n === 0 ? "Top pick" : `Option ${n + 1}`}</span>
            </div>
            <p className="mt-1 text-sm leading-snug text-slate-700"><ClaimLine c={o.claim} k={`d${n}`} onCite={onCite} /></p>
            <OptionRows ids={[...o.claim.sources, ...o.items.flatMap(c => c.sources)]} recs={recs} place={o.name} onAsk={onAsk} />
            {o.items.length > 0 && (
              <ul className="mt-2 pt-2 border-t border-slate-100 space-y-1.5 text-[13px] text-slate-600">
                {[...o.items].sort((a, b) => rank(a) - rank(b)).map((c, i) => (
                  <li key={i} className="flex gap-1.5 leading-snug"><span className="mt-0.5 text-indigo-500 shrink-0">{iconOf(c)}</span><span><ClaimLine c={c} k={`o${n}-${i}`} onCite={onCite} /></span></li>
                ))}
              </ul>
            )}
          </section>
        ))}
      </div>
      {unplaced.length > 0 && (
        <ul className="space-y-1 text-sm">{unplaced.map((c, i) => <li key={i} className="flex gap-1.5"><span className="mt-0.5 text-indigo-500 shrink-0">{iconOf(c)}</span><span><ClaimLine c={c} k={`u${i}`} onCite={onCite} /></span></li>)}</ul>
      )}
    </div>
  );
}

function KaiClaims({ claims, onCite, onAsk }: { claims: Claim[]; onCite?: (id: string) => void; onAsk?: (q: string) => void }) {
  const notes = claims.filter(c => !c.sources.length && !CAVEAT.test(c.text));
  const caveats = claims.filter(c => CAVEAT.test(c.text));
  const order: string[] = [];
  const groups: Record<string, Claim[]> = {};
  claims.filter(c => c.sources.length && !CAVEAT.test(c.text)).forEach(c => {
    const t = CLAIM_GROUPS[claimTable(c)] ? CLAIM_GROUPS[claimTable(c)].title : "Details";
    if (!groups[t]) { groups[t] = []; order.push(t); }
    groups[t].push(c);
  });
  if (!order.length && !caveats.length) {  // a refusal: plain sentences
    return <div className="space-y-1.5">{notes.map((c, i) => <p key={i}><ClaimLine c={c} k={`n${i}`} onCite={onCite} /></p>)}</div>;
  }
  const iconFor = (title: string) => Object.values(CLAIM_GROUPS).find(g => g.title === title)?.icon ?? <Info className="w-3.5 h-3.5" />;
  const dests = groups["Destination"] ?? [];
  const extras = (
    <>
      {caveats.map((c, i) => (
        <div key={`c${i}`} className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900"><ClaimLine c={c} k={`c${i}`} onCite={onCite} /></div>
      ))}
      {notes.length > 0 && (
        <div className="rounded-xl border border-indigo-100 bg-indigo-50/60 px-3 py-2 text-sm text-slate-700 space-y-1">
          <div className="text-[11px] font-semibold uppercase tracking-wide text-indigo-700">Next step</div>
          {notes.map((c, i) => <p key={i}><ClaimLine c={c} k={`n${i}`} onCite={onCite} /></p>)}
        </div>
      )}
    </>
  );
  if (dests.length >= 2) {
    const rest = order.filter(t => t !== "Destination").flatMap(t => groups[t]);
    return <div className="space-y-3"><KaiOptions dests={dests} rest={rest} onCite={onCite} onAsk={onAsk} />{extras}</div>;
  }
  return (
    <div className="space-y-3">
      {order.map(title => (
        <section key={title}>
          <h5 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-indigo-700">{iconFor(title)}{title}</h5>
          <ul className="mt-1 space-y-1 text-[15px]">
            {groups[title].map((c, i) => <li key={i} className="leading-snug"><ClaimLine c={c} k={`${title}-${i}`} onCite={onCite} /></li>)}
          </ul>
        </section>
      ))}
      {extras}
    </div>
  );
}

// The check Kai ran on its own answer. A failure names the claim and why, in plain words.
function CheckBadge({ kind, check, passed }: { kind: string; check: string; passed: string }) {
  if (check === "passed") {
    return <div className="mt-2.5 inline-flex items-center gap-1.5 rounded-full bg-indigo-600 border border-indigo-600 px-2.5 py-0.5 text-xs font-medium text-white">{"\u2713"} {kind} passed <span className="font-normal text-indigo-100">&middot; {passed}</span></div>;
  }
  const m = check.match(/grounding ([\d.]+) is below ([\d.]+):\s*"?(.*?)"?$/i);
  return (
    <div title={check} className="mt-2.5 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
      <div className="flex items-center gap-1.5 font-semibold"><ShieldAlert className="w-3.5 h-3.5" aria-hidden="true" />{kind} flagged a claim</div>
      {m ? <p className="mt-1">The records only weakly support <i>&ldquo;{m[3].trim()}&hellip;&rdquo;</i> (grounding {m[1]}, needs {m[2]}). Open its record before you rely on it.</p>
        : <p className="mt-1">{check.replace(/^FAILED:\s*/i, "")}</p>}
    </div>
  );
}

// One card per package, best first; "Why this one" opens one row per need, each with the record it cites.
function KaiPackages({ result, onCite }: { result: PackagesResult; onCite?: (id: string) => void }) {
  const mark = (st: string) => st === "yes" ? <span className="text-emerald-600 font-bold">{"\u2713"}</span>
    : st === "no" ? <span className="text-red-600 font-bold">{"\u2717"}</span> : <span className="text-amber-600 font-bold">?</span>;
  const cite = (id: string | null) => id ? (
    <button type="button" onClick={() => onCite?.(id)} className="text-[11px] text-indigo-600 hover:text-indigo-800 underline decoration-dotted whitespace-nowrap">{id}</button>) : null;
  return (
    <div className="space-y-2.5">
      <p>{result.heading || `${result.packages.length} package${result.packages.length === 1 ? "" : "s"}, ranked for your trip.`}</p>
      {result.packages.map(k => (
        <div key={k.rank} className="rounded-xl border border-slate-200 bg-white p-3 text-sm">
          <div className="flex items-start justify-between gap-2">
            <div className="font-semibold text-slate-900">{k.rank}. {k.destination} <span className="font-normal text-slate-500">&middot; {k.stay}</span></div>
            <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${k.fits === k.needs ? "bg-emerald-50 text-emerald-800 border border-emerald-200" : "bg-slate-50 text-slate-700 border border-slate-200"}`}>
              fits {k.fits} of {k.needs}{k.unknown ? `, ${k.unknown} unknown` : ""}</span>
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-600">
            <span>{k.flight}</span>{cite(k.flight_record)}<span>&middot; ${Math.round(k.price_usd)}/night</span>{cite(k.stay_record)}
          </div>
          <p className="mt-1.5 text-slate-700">{k.summary}</p>
          <details className="mt-1.5">
            <summary className="cursor-pointer text-xs font-medium text-indigo-700 select-none">Why this one</summary>
            <table className="mt-1.5 w-full text-xs"><tbody>
              {k.rows.map(r => (
                <tr key={r.need} className="border-b border-slate-50 last:border-0 align-top">
                  <td className="py-1 pr-2 whitespace-nowrap text-slate-600">{r.need}</td>
                  <td className="py-1 pr-2">{mark(r.status)}</td>
                  <td className="py-1 pr-2 text-slate-800">{r.shows}</td>
                  <td className="py-1">{r.status === "?" && r.shows === "none found" ? null : cite(r.cite)}</td>
                </tr>))}
            </tbody></table>
          </details>
        </div>
      ))}
      {result.ruled_out.length > 0 && (
        <p className="text-xs text-slate-500">Ruled out: {result.ruled_out.map(r => `${r.destination} (${r.why})`).join("; ")}</p>)}
    </div>
  );
}

// ---- Search history: the traveler's saved trip requests, and the lab's (kai_packages.saved_trips).
// Opening it only lists them; Kai's packages run when the traveler selects "Show packages" on one. ----
interface SavedTrip { request_id: number; created_at: string; contract: Record<string, string>; request: string; }
function SavedTrips({ signedIn, busy, onShow }: { signedIn: boolean; busy: boolean; onShow: (requestId: number, label: string) => void }) {
  const [data, setData] = useState<{ mine: SavedTrip[]; lab: SavedTrip[]; error?: string } | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    if (!signedIn) return;
    fetch(`${API_BASE}/api/kai-saved-trips`, { headers: consoleHeaders(), credentials: "same-origin" })
      .then(r => (r.status === 401 ? Promise.reject(new Error("Sign in to Kai's chat to see your search history.")) : r.json()))
      .then(setData).catch(e => setFailed(e instanceof Error && e.message.startsWith("Sign in") ? e.message : "Backend not connected."));
  }, [signedIn]);
  const label = (t: SavedTrip) => [t.contract.where, t.contract.when, t.contract.who].filter(Boolean).join(" \u00b7 ")
    || (t.request.length > 60 ? `${t.request.slice(0, 58).trim()}\u2026` : t.request) || `request ${t.request_id}`;
  const group = (title: string, note: string, trips: SavedTrip[], empty: string) => (
    <section className="mt-5 first:mt-0">
      <div className="flex items-center gap-2">
        <h4 className="text-xs font-bold uppercase tracking-wide text-indigo-700">{title}</h4>
        <span className="text-[11px] font-semibold rounded-full bg-indigo-50 text-indigo-700 px-2 py-0.5">{trips.length}</span>
        <span className="text-xs text-slate-400">{note}</span>
      </div>
      {trips.length === 0 ? (
        <div className="mt-2 flex items-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50 px-3 py-3 text-sm text-slate-500">
          <Sparkles className="w-4 h-4 text-indigo-400 shrink-0" aria-hidden="true" />{empty}
        </div>
      ) : (
        <ul className="mt-2 space-y-2">
          {trips.map(t => (
            <li key={t.request_id} className="flex items-start gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2.5 hover:border-indigo-200 hover:shadow-sm transition-all">
              <Scene kind={sceneFor(t.contract.where, t.request)} seed={String(t.request_id)} className="w-16 rounded-md mt-0.5" />
              <details className="flex-1 min-w-0 group">
                <summary className="cursor-pointer select-none list-none">
                  <div className="text-sm font-semibold text-slate-900 truncate">{label(t)}</div>
                  <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                    <span className="inline-flex items-center gap-1"><Clock className="w-3 h-3" />{t.created_at}</span>
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">request {t.request_id}</span>
                    <span className="text-indigo-600 group-open:hidden">&#9656; details</span>
                    <span className="text-indigo-600 hidden group-open:inline">&#9662; details</span>
                  </div>
                </summary>
                <table className="mt-2 w-full text-sm"><tbody>
                  {CONTRACT_ROWS.map(([k, name]) => (
                    <tr key={k} className="border-b border-slate-100 last:border-0 align-top">
                      <td className="py-1 pr-3 whitespace-nowrap text-xs font-medium text-slate-500">{name}</td>
                      <td className="py-1 text-slate-800">{t.contract[k] || <span className="text-slate-400">not set</span>}</td>
                    </tr>))}
                  <tr className="align-top"><td className="py-1 pr-3 whitespace-nowrap text-xs font-medium text-slate-500">Request</td>
                    <td className="py-1 text-slate-600">{t.request}</td></tr>
                </tbody></table>
              </details>
              <button type="button" onClick={() => onShow(t.request_id, label(t))} disabled={busy}
                className="shrink-0 inline-flex items-center gap-1.5 bg-gradient-to-r from-indigo-500 to-purple-600 text-white hover:from-indigo-600 hover:to-purple-700 font-semibold rounded-full px-3 py-1 text-sm shadow-sm disabled:opacity-40">
                <Sparkles className="w-3.5 h-3.5" aria-hidden="true" />Show packages</button>
            </li>))}
        </ul>)}
    </section>
  );
  return (
    <div className="bg-white border border-slate-200 rounded-2xl p-5 mb-4 shadow-sm">
      <div className="flex items-start gap-3 pb-4 mb-4 border-b border-slate-100">
        <div className="rounded-xl p-2 bg-gradient-to-br from-indigo-500 to-purple-600 shrink-0"><ClipboardList className="w-5 h-5 text-white" aria-hidden="true" /></div>
        <div>
          <h3 className="text-lg font-bold text-slate-900">Search history</h3>
          <p className="text-sm text-slate-500">Trip requests you agreed with Kai. <b className="font-semibold text-slate-700">Show packages</b> opens Kai&apos;s picks in the chat.</p>
        </div>
      </div>
      {!signedIn ? <p className="text-sm text-slate-500">Sign in to Kai&apos;s chat to see your search history.</p>
        : failed ? <p className="text-sm text-red-600">{failed}</p>
        : !data ? <p className="text-sm text-slate-400 flex items-center gap-2"><Loader2 className="w-3.5 h-3.5 animate-spin" /> Reading your search history&hellip;</p>
        : <>
            {data.error && <p className="text-sm text-red-600 mb-2">{data.error}</p>}
            {group("Your searches", "newest first", data.mine, "None yet. In Kai's chat, select Find Trip Packages, then Search now.")}
            {group("Lab requests", "saved by prepare_request.py", data.lab, "None yet. Run prepare_request.py in the lab.")}
          </>}
    </div>
  );
}

// The agreed request, before any search runs. The buttons work on the newest contract only.
function ContractCard({ contract, active, onSearch, onChange }: { contract: KaiContract; active: boolean; onSearch: () => void; onChange: () => void }) {
  return (
    <div className="space-y-2.5">
      <p>Here is what I will search for. Is this right?</p>
      <div className="rounded-xl border border-slate-200 bg-white p-3 text-sm">
        <div className="flex items-center gap-1.5 font-semibold text-slate-900"><ClipboardList className="w-4 h-4 text-indigo-500" aria-hidden="true" />Your trip</div>
        <table className="mt-1.5 w-full text-sm"><tbody>
          {CONTRACT_ROWS.map(([k, label]) => (
            <tr key={k} className="border-b border-slate-50 last:border-0 align-top">
              <td className="py-1 pr-3 whitespace-nowrap text-xs font-medium text-slate-500">{label}</td>
              <td className="py-1 text-slate-800">{contract.fields[k] || <span className="text-slate-400">not set</span>}</td>
            </tr>))}
        </tbody></table>
      </div>
      {active && (
        <div className="flex flex-wrap gap-2">
          <button type="button" onClick={onSearch} className="px-4 py-2 bg-gradient-to-r from-indigo-500 to-purple-600 text-white rounded-xl text-sm font-semibold hover:shadow-lg transition-all">Search now</button>
          <button type="button" onClick={onChange} className="px-4 py-2 border border-indigo-200 text-indigo-700 rounded-xl text-sm font-medium hover:bg-indigo-50">Edit</button>
        </div>
      )}
    </div>
  );
}

function BlockedNotice({ kind, text }: { kind: string; text: string }) {
  return (
    <div className="flex gap-2.5">
      <ShieldAlert className="w-5 h-5 shrink-0 text-rose-500 mt-0.5" aria-hidden="true" />
      <div>
        <p>{text}</p>
        <p className="mt-1 text-xs font-medium text-rose-700">Blocked by the guardrail before Kai saw it: {kind}</p>
      </div>
    </div>
  );
}

const hasPlanItems = (p?: TripPlanData) => !!p && !!(p.flight || p.stay || p.car);
const lastPlanIndex = (msgs: Message[]) => {
  for (let i = msgs.length - 1; i >= 0; i--) if (msgs[i].role === "assistant" && hasPlanItems(msgs[i].plan)) return i;
  return -1;
};

// Layer 4: the trip plan holds record IDs; each row is drawn from the record itself.
function TripPlan({ plan, onCite, onBook }: { plan: TripPlanData; onCite?: (id: string) => void; onBook?: (items: BookItem[]) => void }) {
  const ids: string[] = [plan.flight, plan.stay, plan.car].filter(Boolean);
  const [recs, setRecs] = useState<Record<string, Rec | null>>({});
  const [added, setAdded] = useState(false);
  const key = ids.join(",");
  useEffect(() => {
    let live = true;
    Promise.all(ids.map(id => fetchRecord(id).then(r => [id, r] as const))).then(pairs => { if (live) setRecs(Object.fromEntries(pairs)); });
    return () => { live = false; };
  }, [key]);  // eslint-disable-line react-hooks/exhaustive-deps
  const f = plan.flight ? recs[plan.flight] : null, h = plan.stay ? recs[plan.stay] : null, c = plan.car ? recs[plan.car] : null;
  const city = plan.destination ?? "";
  const month = plan.month ? ["January","February","March","April","May","June","July","August","September","October","November","December"][Number(plan.month) - 1] : "";
  const facts = [plan.origin && city ? `${plan.origin} \u2192 ${city}` : city, month, plan.travelers ? `${plan.travelers} travelers` : ""].filter(Boolean).join(" \u00b7 ");
  const chip = (id: string) => (
    <button type="button" onClick={() => onCite?.(id)} title={`Open ${id}`}
      className="ml-1 px-1.5 py-px rounded-md bg-white border border-slate-200 text-[10px] font-medium text-slate-500 hover:border-indigo-400 hover:text-indigo-700">{id.replace("#", " ")}</button>
  );
  return (
    <div className="bg-white rounded-2xl border border-indigo-200 shadow-sm overflow-hidden">
      <div className="px-4 pt-3 pb-2 border-b border-slate-100 flex items-center gap-2">
        <ClipboardList className="w-4 h-4 text-indigo-600" aria-hidden="true" />
        <div>
          <h4 className="text-sm font-bold text-slate-900">Your trip plan</h4>
          {facts && <div className="text-xs text-slate-500">{facts}</div>}
        </div>
      </div>
      <div className="px-4 divide-y divide-slate-100">
        {f && <Row icon={<Plane className="w-4 h-4" />} title={`${f.Airline} ${f.FlightNumber}`} sub={`${f.OriginCity} \u2192 ${f.DestCity} \u00b7 ${String(f.DepartDate).slice(0, 10)} \u00b7 ${f.CabinClass}`} price={money(f.Price)} />}
        {h && <Row icon={<Hotel className="w-4 h-4" />} title={h.name} sub={`${h.star_rating}\u2605 \u00b7 rated ${h.avg_review_score}`} price={money(h.nightly_price_usd, "/night")} />}
        {c && <Row icon={<Car className="w-4 h-4" />} title={`${c.Company} ${c.Model}`} sub={`${c.CarType} \u00b7 ${c.Seats} seats${plan.car_days ? ` \u00b7 ${plan.car_days} days` : ""}`} price={money(c.PricePerDay, "/day")} />}
      </div>
      <div className="flex items-center justify-between gap-2 px-4 py-2 border-t border-slate-100">
        <span className="text-[11px] text-slate-500">From the records{ids.map(id => <span key={id}>{chip(id)}</span>)}</span>
        {onBook && (f || h || c) && (
          <button type="button" disabled={added}
            onClick={() => {
              onBook([
                ...(f ? [{ type: "Flights" as const, data: { airline: f.Airline, flightNumber: f.FlightNumber, origin: f.OriginCity, destination: f.DestCity, departDate: f.DepartDate, price: Number(f.Price) } }] : []),
                ...(h ? [{ type: "Hotels" as const, data: { name: h.name, city, price: Number(h.nightly_price_usd) } }] : []),
                ...(c ? [{ type: "Cars" as const, data: { type: c.CarType, model: c.Model, company: c.Company, city, pricePerDay: Number(c.PricePerDay) } }] : []),
              ]);
              setAdded(true);
            }}
            className="shrink-0 px-4 py-1.5 rounded-full text-sm font-semibold text-white bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-600 hover:to-purple-700 disabled:from-emerald-500 disabled:to-emerald-600">
            {added ? "\u2713 Added to Plan Trip" : "Add to Plan Trip"}
          </button>
        )}
      </div>
    </div>
  );
}

// Traveler sign-in (Amazon Cognito, traveler_auth.py): who is chatting, so Kai keeps each
// traveler's conversations apart and "Delete my data" knows whose to delete.
function TravelerSignIn({ onSignedIn }: { onSignedIn: (username: string) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function signIn(body: Record<string, string>) {
    setBusy(true); setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/traveler/sign-in`, {
        method: "POST", headers: consoleHeaders(), credentials: "same-origin", body: JSON.stringify(body) });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) { setError(d.detail || "Sign-in failed"); return; }
      setPassword("");
      onSignedIn(d.username);
    } catch { setError("Backend not connected"); } finally { setBusy(false); }
  }
  return (
    <div className="max-w-sm mx-auto w-full bg-white rounded-2xl border border-slate-200 p-5 text-left">
      <h4 className="font-bold text-slate-900">Sign in to chat with Kai</h4>
      <p className="text-sm text-slate-500 mt-1">Kai remembers your conversation.</p>
      <button type="button" disabled={busy} onClick={() => signIn({ demo: "bob" })}
        className="mt-4 w-full px-3 py-2.5 rounded-xl bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-600 hover:to-purple-700 text-sm font-semibold text-white shadow-sm hover:shadow-md transition-all disabled:opacity-50">
        Sign in as Bob
      </button>
      <div className="mt-1 text-[11px] text-slate-400 text-center">The demo traveler that setup created</div>
      <form className="mt-4 space-y-2" onSubmit={e => { e.preventDefault(); signIn({ username, password }); }}>
        <input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" placeholder="Username" maxLength={128}
          className="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:border-indigo-400" />
        <input value={password} onChange={e => setPassword(e.target.value)} type="password" autoComplete="current-password" placeholder="Password" maxLength={256}
          className="w-full px-3 py-2 border border-slate-200 rounded-lg text-sm focus:outline-none focus:border-indigo-400" />
        <button disabled={busy || !username.trim() || !password} className="w-full py-2 rounded-lg bg-gradient-to-r from-indigo-500 to-purple-600 text-white text-sm font-semibold disabled:opacity-50 inline-flex items-center justify-center gap-2">
          {busy && <Loader2 className="w-4 h-4 animate-spin" />} Sign in
        </button>
      </form>
      {error && <p className="mt-2 text-sm text-red-600" role="alert">{error}</p>}
    </div>
  );
}

// Under Kai's greeting: pick each part of the trip from a dropdown and Kai gets one message
const TB_PLACES = ["Kyoto","Barcelona","Reykjavik","Queenstown","Santorini","Bali","Zermatt","Marrakech","Banff","Lisbon","Cape Town","Tokyo","Rome","Paris","Dubrovnik","Chiang Mai","Machu Picchu","Serengeti"];
const TB_KINDS: Record<string, string> = { beach: "Beach trip", snow: "Snow holiday", city: "City break", safari: "Safari", any: "Holiday" };
const TB_MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
const TB_WHO: Record<string, string> = { family: "for my family with two kids", couple: "for two adults", solo: "for me", friends: "for a group of friends" };
const TB_FROM = ["London","New York","Paris","Amsterdam","Dubai","Istanbul","Bangkok"];
const TB_NEED: Record<string, string> = { car: "We need a rental car.", hotel: "We need a hotel.", both: "We need a hotel and a rental car.", kids: "Kids love being in the water.", none: "" };

function TripBuilder({ onAsk }: { onAsk: (q: string) => void }) {
  const [kind, setKind] = useState("beach");
  const [place, setPlace] = useState("Santorini");
  const [month, setMonth] = useState("July");
  const [who, setWho] = useState("family");
  const [from, setFrom] = useState("London");
  const [need, setNeed] = useState("car");
  const q = `${TB_KINDS[kind]}${place ? ` in ${place}` : ""} ${TB_WHO[who]} in ${month}, flying from ${from}.${TB_NEED[need] ? " " + TB_NEED[need] : ""}`;
  const sel = "w-full border border-slate-200 bg-white rounded-lg px-2 py-1.5 text-sm text-slate-800";
  const field = (label: string, el: ReactNode) => (
    <label className="flex flex-col gap-1 text-xs font-semibold text-slate-500">{label}{el}</label>
  );
  return (
    <div className="border border-indigo-200 bg-white rounded-xl p-3 space-y-2">
      <div className="grid grid-cols-2 gap-2">
        {field("What kind of place", <select className={sel} value={kind} onChange={e => setKind(e.target.value)}>
          <option value="beach">Beach</option><option value="snow">Snow</option><option value="city">City</option><option value="safari">Safari</option><option value="any">Any</option>
        </select>)}
        {field("Where", <select className={sel} value={place} onChange={e => setPlace(e.target.value)}>
          <option value="">Anywhere</option>{TB_PLACES.map(d => <option key={d}>{d}</option>)}
        </select>)}
        {field("When", <select className={sel} value={month} onChange={e => setMonth(e.target.value)}>
          {TB_MONTHS.map(m => <option key={m}>{m}</option>)}
        </select>)}
        {field("Who is travelling", <select className={sel} value={who} onChange={e => setWho(e.target.value)}>
          <option value="family">Family with two kids</option><option value="couple">Two adults</option><option value="solo">Just me</option><option value="friends">Group of friends</option>
        </select>)}
        {field("Flying from", <select className={sel} value={from} onChange={e => setFrom(e.target.value)}>
          {TB_FROM.map(c => <option key={c}>{c}</option>)}
        </select>)}
        {field("Also need", <select className={sel} value={need} onChange={e => setNeed(e.target.value)}>
          <option value="car">Rental car</option><option value="hotel">Hotel</option><option value="both">Hotel and rental car</option><option value="kids">Water activities for kids</option><option value="none">Nothing else</option>
        </select>)}
      </div>
      <p className="text-xs text-slate-500 italic">{q}</p>
      <button type="button" onClick={() => onAsk(q)} className="w-full bg-indigo-600 text-white text-sm font-semibold rounded-lg px-3 py-2 hover:bg-indigo-700">Ask Kai</button>
    </div>
  );
}

// Which part of the job a tool call belongs to, for the icon and colour of its row.
const PHASE: Record<string, { name: string; icon: ReactNode }> = {
  search_destinations: { name: "Search", icon: <Search className="w-3.5 h-3.5" /> },
  graph_facts: { name: "Search", icon: <MapPin className="w-3.5 h-3.5" /> },
  find_flights: { name: "Look up", icon: <Plane className="w-3.5 h-3.5" /> },
  search_stays: { name: "Look up", icon: <Hotel className="w-3.5 h-3.5" /> },
  search_cars: { name: "Look up", icon: <Car className="w-3.5 h-3.5" /> },
  list_activities: { name: "Look up", icon: <Ticket className="w-3.5 h-3.5" /> },
  assess_flight_delay: { name: "Look up", icon: <Clock className="w-3.5 h-3.5" /> },
  get_record: { name: "Read", icon: <Info className="w-3.5 h-3.5" /> },
  update_trip_plan: { name: "Plan", icon: <ClipboardList className="w-3.5 h-3.5" /> },
  price_trip: { name: "Plan", icon: <Briefcase className="w-3.5 h-3.5" /> },
  check_answer: { name: "Check", icon: <ShieldAlert className="w-3.5 h-3.5" /> },
  check_claims: { name: "Check", icon: <ShieldAlert className="w-3.5 h-3.5" /> },
};
const SLOW_MS = 5000;
const secs = (ms: number) => ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;

// One row per tool call: fixed height, so the list grows downwards and never reflows.
function ToolRows({ steps }: { steps: KaiStep[] }) {
  const list = mergeChecks(steps);
  const max = Math.max(1000, ...list.map(s => s.ms ?? 0));
  const revised = Number(list.find(s => isCheck(s.tool))?.args?.revised ?? 0);
  return (
    <ol className="space-y-0.5" aria-label="Tools Kai called">
      {list.map(s => {
        const slow = (s.ms ?? 0) > SLOW_MS;
        const tone = s.state === "failed" ? "text-red-600" : s.state === "refused" ? "text-amber-700" : s.state === "running" ? "text-indigo-600" : slow ? "text-amber-700" : "text-slate-600";
        return (
          <li key={s.id} title={`${s.tool}(${JSON.stringify(s.args)})`} className="h-6 grid grid-cols-[1rem_minmax(0,1fr)_4rem_3.5rem] items-center gap-2 text-xs">
            <span className={tone} aria-hidden="true">{s.state === "running" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : (PHASE[s.tool]?.icon ?? <Info className="w-3.5 h-3.5" />)}</span>
            <span className={`truncate ${tone}`}>
              <span className="text-slate-400 mr-1.5">{PHASE[s.tool]?.name ?? "Tool"}</span>
              {isCheck(s.tool) && revised ? `${stepLabel(s)} (revised ${revised}×)` : stepLabel(s)}
              {s.state === "failed" && " · failed"}
            </span>
            <span className="h-1.5 rounded-full bg-slate-100 overflow-hidden" aria-hidden="true">
              {s.ms != null && <span className={`block h-full rounded-full ${slow ? "bg-orange-500" : s.state === "failed" ? "bg-red-400" : "bg-indigo-500"}`} style={{ width: `${Math.max(4, Math.round((s.ms / max) * 100))}%` }} />}
            </span>
            <span className={`text-right tabular-nums ${slow ? "text-amber-700 font-medium" : "text-slate-400"}`}>{s.ms != null ? secs(s.ms) : s.state === "running" ? "…" : ""}</span>
          </li>
        );
      })}
    </ol>
  );
}

function stepSummary(steps: KaiStep[]): string {
  const list = mergeChecks(steps);
  const calls = list.filter(s => !isCheck(s.tool)).length;
  const totalMs = list.reduce((t, s) => t + (s.ms ?? 0), 0);
  const check = list.find(s => isCheck(s.tool));
  const revised = Number(check?.args?.revised ?? 0);
  const what = check?.tool === "check_claims" ? "claim check" : "citation check";
  const checkText = !check ? "" : check.state === "running" ? `running the ${what}`
    : check.state === "done" ? `${what} passed${revised ? ` after ${revised} revision${revised > 1 ? "s" : ""}` : ""}` : `${what} failed`;
  return `${calls} tool call${calls === 1 ? "" : "s"} · ${secs(totalMs)}${checkText ? ` · ${checkText}` : ""}`;
}

// After the answer: one line, open it to see the calls.
function ToolChips({ steps }: { steps: KaiStep[] }) {
  const [open, setOpen] = useState(false);
  if (!steps.length) return null;
  return (
    <div>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="text-xs text-slate-500 hover:text-indigo-700 flex items-center gap-1">
        <span aria-hidden="true">{open ? "▾" : "▸"}</span>{stepSummary(steps)}
      </button>
      {open && <div className="mt-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2"><ToolRows steps={steps} /></div>}
    </div>
  );
}

// While Kai works: what it is doing now, a running clock, and the calls so far.
function LiveProgress({ steps, start, showTools, label }: { steps: KaiStep[]; start: number; showTools: boolean; label?: string | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, []);
  const elapsed = start ? Math.max(0, Math.floor((now - start) / 1000)) : 0;
  const calls = mergeChecks(steps).filter(s => !isCheck(s.tool)).length;
  return (
    <div className="max-w-[85%] rounded-2xl border border-indigo-100 bg-white px-3 py-2.5 shadow-sm" aria-label="Progress">
      <div className="flex items-center gap-2 text-sm text-slate-600" role="status" aria-live="polite">
        <Loader2 className="w-3.5 h-3.5 animate-spin text-indigo-500" aria-hidden="true" />
        <span className="font-medium">{label && !steps.length ? label : stepWorking(steps[steps.length - 1])}</span>
        <span className="ml-auto text-xs text-slate-400 tabular-nums">{calls} call{calls === 1 ? "" : "s"} &middot; {elapsed} s</span>
      </div>
      {showTools && steps.length > 0 && <div className="mt-2 pt-2 border-t border-slate-100"><ToolRows steps={steps} /></div>}
    </div>
  );
}

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

// Shown on Home before the first search; selecting one runs a destination search.
const POPULAR: { name: string; note: string }[] = [
  { name: "Mallorca", note: "Beaches and coves" }, { name: "Santorini", note: "Greek island views" },
  { name: "Barcelona", note: "City and beach" }, { name: "Kyoto", note: "Temples and gardens" },
  { name: "Banff", note: "Mountain lakes" }, { name: "Zermatt", note: "Ski and snow" },
  { name: "Serengeti", note: "Safari" }, { name: "Reykjavik", note: "Northern lights" },
];

type Tab = "Destinations" | "Flights" | "Hotels" | "Activities" | "Cars" | "Plan Trip" | "Search history";
type SearchTab = Exclude<Tab, "Plan Trip" | "Search history">;
type Component = "Flights" | "Hotels" | "Activities" | "Cars";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Row = Record<string, any>;
interface TripItem { id: number; type: Component; data: Row; }

export default function Home() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [activeTab, setActiveTab] = useState<Tab>("Destinations");
  const [wizardStarted, setWizardStarted] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // Search inputs (shared across the standalone tabs and the Plan Trip tab)
  const [destQ, setDestQ] = useState("tropical beach");
  const [flightFrom, setFlightFrom] = useState("");
  const [flightTo, setFlightTo] = useState("");
  const [flightDate, setFlightDate] = useState("");
  const [flightReturn, setFlightReturn] = useState("");
  const [tripType, setTripType] = useState<"round" | "oneway">("round");
  const [cabinClass, setCabinClass] = useState("");
  const [passengers, setPassengers] = useState(1);
  const [hotelDest, setHotelDest] = useState("");
  const [hotelCheckin, setHotelCheckin] = useState("");
  const [hotelCheckout, setHotelCheckout] = useState("");
  const [rooms, setRooms] = useState(1);
  const [guests, setGuests] = useState(2);
  const [actQ, setActQ] = useState("");
  const [carLoc, setCarLoc] = useState("");
  const [carType, setCarType] = useState("");
  const [carSeats, setCarSeats] = useState(1);

  // Plan Trip state
  const [tripComponent, setTripComponent] = useState<Component>("Flights");
  const [trip, setTrip] = useState<TripItem[]>([]);

  // Results
  const [results, setResults] = useState<Row[]>([]);
  const [meta, setMeta] = useState<{ count: number; ms?: number; source?: string }>({ count: 0 });
  const [searching, setSearching] = useState(false);
  const [searchErr, setSearchErr] = useState<string | null>(null);
  // Set when a search is missing a required field, or before the first search
  const [hint, setHint] = useState<string | null>("");

  const scrollToBottom = () => messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  useEffect(() => { scrollToBottom(); }, [messages]);

  // What each tab needs before it searches; an empty search returns nothing
  function missingField(kind: SearchTab, q?: string): string | null {
    if (kind === "Destinations") return (q ?? destQ).trim() ? null : "";  // empty: stay idle, no message
    if (kind === "Flights") {
      if (!flightFrom.trim() || !flightTo.trim()) return "Enter where you fly from and where you fly to.";
      if (!flightDate) return "Pick a departure date.";
      if (tripType === "round" && !flightReturn) return "Pick a return date, or choose One-way.";
      if (tripType === "round" && flightReturn < flightDate) return "The return date is before the departure date.";
      return null;
    }
    if (kind === "Hotels") {
      if (!hotelDest.trim()) return "Enter a city or an amenity.";
      if (!hotelCheckin || !hotelCheckout) return "Pick check-in and check-out dates.";
      if (hotelCheckout <= hotelCheckin) return "Check-out must be after check-in.";
      return null;
    }
    if (kind === "Activities") return actQ.trim() ? null : "Enter an activity, for example: diving.";
    return carLoc.trim() ? null : "Enter a pick-up city.";
  }

  async function runSearch(kind: SearchTab, q?: string) {
    const missing = missingField(kind, q);
    setSearchErr(null);
    if (missing !== null) {
      setResults([]);
      setMeta({ count: 0 });
      setHint(missing);
      return;
    }
    setHint(null);
    setSearching(true);
    try {
      let url = "";
      if (kind === "Destinations") {
        url = `${API_BASE}/api/search?q=${encodeURIComponent(q ?? destQ)}&topk=8`;
      } else if (kind === "Flights") {
        const ret = tripType === "round" ? flightReturn : "";
        url = `${API_BASE}/api/flights?origin=${encodeURIComponent(airportOrText(flightFrom))}&destination=${encodeURIComponent(airportOrText(flightTo))}&date=${encodeURIComponent(flightDate)}&return_date=${encodeURIComponent(ret)}&cabin_class=${encodeURIComponent(cabinClass)}&passengers=${passengers}&topk=8`;
      } else if (kind === "Hotels") {
        url = `${API_BASE}/api/hotels?destination=${encodeURIComponent(hotelDest)}&checkin=${encodeURIComponent(hotelCheckin)}&checkout=${encodeURIComponent(hotelCheckout)}&rooms=${rooms}&guests=${guests}&topk=8`;
      } else if (kind === "Activities") {
        url = `${API_BASE}/api/activities?q=${encodeURIComponent(actQ)}&topk=8`;
      } else {
        url = `${API_BASE}/api/cars?location=${encodeURIComponent(carLoc)}&car_type=${encodeURIComponent(carType)}&seats=${carSeats}&topk=8`;
      }

      const res = await fetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (data.error) throw new Error(data.error);
      setResults(data.results || []);
      setMeta({ count: data.count ?? (data.results || []).length, ms: data.latency_ms, source: data.source });
    } catch (e) {
      setResults([]);
      setSearchErr(e instanceof Error ? e.message : "Search failed");
    } finally {
      setSearching(false);
    }
  }


  // Keep the Kai conversation when you leave this page (SRE Dashboard, Hybrid Search) and come back.
  // Each conversation has an ID; follow-up questions reuse it, so Kai keeps the context.
  const CHAT_KEY = "atlas-kai-chat";
  // The signed-in traveler: undefined while checking, null when signed out
  const [traveler, setTraveler] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    fetch(`${API_BASE}/api/traveler/me`, { headers: consoleHeaders(), credentials: "same-origin" })
      .then(r => (r.ok ? r.json() : null)).then(d => setTraveler(d?.username ?? null)).catch(() => setTraveler(null));
  }, []);
  const [chatRestored, setChatRestored] = useState(false);
  const [liveSteps, setLiveSteps] = useState<KaiStep[]>([]);
  const [liveStart, setLiveStart] = useState(0);
  const [liveLabel, setLiveLabel] = useState<string | null>(null);
  // The intent flow in progress (null when the chat is a normal Kai conversation)
  const [intent, setIntent] = useState<IntentState | null>(null);
  const [savedTripsKey, setSavedTripsKey] = useState(0);
  useEffect(() => { if (liveSteps.length) messagesEndRef.current?.scrollIntoView({ block: "end" }); }, [liveSteps.length]);
  const [showTools, setShowTools] = useState(true);
  const conversation = useRef<{ id: string; fresh: boolean }>({ id: "", fresh: true });
  const saveChat = (fields: Record<string, unknown>) => {
    const saved = JSON.parse(sessionStorage.getItem(CHAT_KEY) || "{}");
    sessionStorage.setItem(CHAT_KEY, JSON.stringify({ ...saved, ...fields }));
  };
  useEffect(() => {
    ensureConsoleSession(API_BASE);
    try {
      const saved = JSON.parse(sessionStorage.getItem(CHAT_KEY) || "null");
      conversation.current = { id: saved?.conversationId || newConversationId(), fresh: saved?.fresh ?? true };
      if (saved?.showTools === false) setShowTools(false);
      if (saved?.messages?.length) { setMessages(saved.messages); setWizardStarted(true); }
      if (saved?.intent) setIntent(saved.intent);
      if (saved?.p4Job?.job_id) {
        const job = saved.p4Job as P4Job;
        const id = conversation.current.id;
        const show = job.kind === "packages" ? showPackages : job.kind === "clarify" ? showQuestions : showContract;
        busy(P4_LABEL[job.kind] ?? "Working", () => show(id, job, true));
      }
      if (saved?.pendingJob) {
        const id = conversation.current.id;
        setIsLoading(true);
        kaiReply({ type: "pending", job_id: saved.pendingJob, message: "" })
          .then(reply => { if (conversation.current.id === id) setMessages(prev => [...prev, { role: "assistant", content: reply.message, steps: reply.steps, check: reply.check, claims: reply.claims, plan: reply.plan, blocked: reply.blocked }]); })
          .finally(() => { if (conversation.current.id === id) setIsLoading(false); });
      }
    } catch { conversation.current = { id: newConversationId(), fresh: true }; }
    setChatRestored(true);
    /* eslint-disable-next-line */
  }, []);
  useEffect(() => {
    if (!chatRestored) return;
    saveChat({ messages, conversationId: conversation.current.id, fresh: conversation.current.fresh, showTools, intent });
    /* eslint-disable-next-line */
  }, [messages, chatRestored, showTools, intent]);

  // Clicking a citation opens the record it points to: "no record, no claim", checked by you.
  const [record, setRecord] = useState<{ id: string; fields?: Record<string, unknown>; database?: string; note?: string; error?: string } | null>(null);
  async function openRecord(id: string) {
    setRecord({ id });
    try {
      const r = await fetch(`${API_BASE}/api/record/${encodeURIComponent(id)}`, { headers: consoleHeaders(), credentials: "same-origin" });
      setRecord(r.ok ? { id, ...(await r.json()) } : { id, error: r.status === 404 ? "No such record" : `HTTP ${r.status}` });
    } catch { setRecord({ id, error: "Backend not connected" }); }
  }

  // Chat width, adjustable by dragging the chat's left edge, remembered in this browser
  const [chatW, setChatW] = useState(420);
  useEffect(() => { const w = Number(localStorage.getItem("atlas-chat-width")); if (w >= 360) setChatW(w); }, []);
  function saveChatW(w: number) { setChatW(w); try { localStorage.setItem("atlas-chat-width", String(w)); } catch { /* private mode */ } }
  function startResize(e: React.MouseEvent) {
    e.preventDefault();
    const move = (ev: MouseEvent) => setChatW(Math.max(360, Math.min(window.innerWidth - 420, window.innerWidth - ev.clientX)));
    const up = (ev: MouseEvent) => {
      saveChatW(Math.max(360, Math.min(window.innerWidth - 420, window.innerWidth - ev.clientX)));
      window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up);
      document.body.style.cursor = ""; document.body.style.userSelect = "";
    };
    document.body.style.cursor = "col-resize"; document.body.style.userSelect = "none";
    window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
  }

  async function signOut() {
    await fetch(`${API_BASE}/api/traveler/sign-out`, { method: "POST", headers: consoleHeaders(), credentials: "same-origin" }).catch(() => null);
    newConversation();
    setTraveler(null);
  }

  function newConversation() {
    conversation.current = { id: newConversationId(), fresh: true };
    sessionStorage.removeItem(CHAT_KEY);
    setMessages([]);
    setLiveSteps([]);
    setIsLoading(false);
    setInput("");
    setWizardStarted(false);
    setIntent(null);
  }

  // A saved search fills the form, then searches once React has applied the new values
  const [pendingSearch, setPendingSearch] = useState<SearchTab | null>(null);
  useEffect(() => {
    if (pendingSearch) { runSearch(pendingSearch); setPendingSearch(null); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingSearch]);
  function applySaved(tab: keyof typeof SAVED_BY_TAB, f: SavedFill) {
    const v = f.set;
    if (tab === "Flights") {
      setFlightFrom(String(v.from)); setFlightTo(String(v.to)); setFlightDate(String(v.date));
      setTripType(v.trip === "round" ? "round" : "oneway"); setFlightReturn(v.ret ? String(v.ret) : "");
    } else if (tab === "Hotels") {
      setHotelDest(String(v.dest)); setHotelCheckin(String(v.in)); setHotelCheckout(String(v.out));
    } else if (tab === "Activities") {
      setActQ(String(v.q));
    } else {
      setCarLoc(String(v.loc)); setCarType(String(v.type)); setCarSeats(Number(v.seats));
    }
    setPendingSearch(tab);
  }

  function switchTab(tab: Tab) {
    setActiveTab(tab);
    setResults([]);
    setMeta({ count: 0 });
    setSearchErr(null);
    setHint(tab === "Plan Trip" || tab === "Search history" ? null : "");
  }

  function switchComponent(c: Component) {
    setTripComponent(c);
    setResults([]);
    setMeta({ count: 0 });
    setSearchErr(null);
  }

  function addToTrip(type: Component, data: Row) {
    setTrip(prev => [...prev, { id: Date.now() + Math.random(), type, data }]);
  }
  // "Book this trip" on a Kai package: add its flight, stay, car and activity to Plan Trip
  function bookPackage(items: { type: Component; data: Row }[]) {
    items.forEach(it => addToTrip(it.type, it.data));
    switchTab("Plan Trip");
  }
  function removeFromTrip(id: number) {
    setTrip(prev => prev.filter(i => i.id !== id));
  }
  function itemPrice(i: TripItem): number {
    if (i.type === "Hotels") return Number(i.data.total ?? i.data.price ?? 0);
    if (i.type === "Cars") return Number(i.data.total ?? i.data.pricePerDay ?? 0);
    return Number(i.data.price ?? 0);
  }
  const tripTotal = Math.round(trip.reduce((s, i) => s + itemPrice(i), 0) * 100) / 100;

  // Agent Kai answers as a background job: poll until the answer is ready (up to 3 minutes),
  // showing each tool call as Kai makes it.
  async function kaiReply(data: { type?: string; job_id?: string; message: string; suggestions?: string[]; detail?: string }): Promise<KaiReply> {
    if (data.detail) return { message: "Open the Atlas site from **AtlasAdventuresURL** in Event outputs to chat with Kai." };
    if (data.type !== "pending" || !data.job_id) return { message: data.message, suggestions: data.suggestions };
    // Coming back to the page re-attaches to the same job: keep its start time and the steps so far.
    const saved = JSON.parse(sessionStorage.getItem(CHAT_KEY) || "{}");
    const resumed = saved.pendingJob === data.job_id;
    const started = resumed && saved.pendingStart ? saved.pendingStart : Date.now();
    const known: KaiStep[] = resumed && Array.isArray(saved.pendingSteps) ? saved.pendingSteps : [];
    saveChat({ pendingJob: data.job_id, pendingStart: started });
    setLiveSteps(known);
    setLiveStart(started);
    let lastSig = JSON.stringify(known);
    try {
      for (let i = 0; i < 120; i++) {
        if (i > 0 || !resumed) await new Promise(r => setTimeout(r, 1500));
        const res = await fetch(`${API_BASE}/api/chat/${data.job_id}`, { headers: consoleHeaders(), credentials: "same-origin" });
        if (res.status === 401) { setTraveler(null); return { message: "Your sign-in has ended. Sign in again to keep chatting." }; }
        const d = await res.json();
        if (d.steps) {
          const sig = JSON.stringify(d.steps);
          if (sig !== lastSig) { lastSig = sig; setLiveSteps(d.steps); saveChat({ pendingSteps: d.steps }); }
        }
        if (d.status === "done") return { message: d.message, steps: d.steps, check: d.citation_check, claims: d.claims, plan: d.plan, blocked: d.blocked };
      }
      return { message: "Kai took too long to answer. Please ask again." };
    } finally {
      saveChat({ pendingJob: null, pendingStart: null, pendingSteps: null });
      setLiveSteps([]);
    }
  }

  // Earlier question-and-answer pairs, in case Kai's session timed out and it needs the context again.
  function history(prior: Message[]) {
    const turns: { q: string; a: string }[] = [];
    prior.forEach((m, i) => {
      const next = prior[i + 1];
      if (m.role === "user" && next?.role === "assistant" && !m.content.startsWith("Hello! I want to plan a trip")) turns.push({ q: m.content, a: next.content });
    });
    return turns.slice(-4);
  }

  async function askKai(msg: string, prior: Message[]) {
    const id = conversation.current.id;
    setMessages([...prior, { role: "user", content: msg }]);
    setIsLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/chat`, {
        method: "POST", headers: consoleHeaders(), credentials: "same-origin",
        body: JSON.stringify({ message: msg, conversation_id: id, history: history(prior), new: conversation.current.fresh }),
      });
      if (res.status === 401) { setTraveler(null); setMessages(prior); return; }
      const data = await res.json();
      if (data.type === "pending") conversation.current.fresh = false;
      const reply = await kaiReply(data);
      if (conversation.current.id !== id) return;  // the traveler started a new conversation meanwhile
      setMessages(prev => [...prev, { role: "assistant", content: reply.message, steps: reply.steps, check: reply.check, suggestions: reply.suggestions, claims: reply.claims, plan: reply.plan, blocked: reply.blocked }]);
    } catch {
      if (conversation.current.id === id) setMessages(prev => [...prev, { role: "assistant", content: "\u26a0\ufe0f Backend not connected." }]);
    } finally { if (conversation.current.id === id) setIsLoading(false); }
  }

  // ---- Pattern 4: Kai's packages, and the intent flow before them (kai_packages.py, kai_intent.py) ----
  // Each step is a background job. Its ID is kept in sessionStorage while the page polls, so a reload
  // picks the job up again.
  const kaiSays = (id: string, m: Omit<Message, "role">) => {
    if (conversation.current.id === id) setMessages(prev => [...prev, { role: "assistant", ...m }]);
  };

  async function busy(label: string, work: () => Promise<void>) {
    const id = conversation.current.id;
    setIsLoading(true);
    setLiveSteps([]); setLiveStart(Date.now()); setLiveLabel(label);
    try { await work(); }
    catch { kaiSays(id, { content: "\u26a0\ufe0f Backend not connected." }); }
    finally { if (conversation.current.id === id) { setIsLoading(false); setLiveLabel(null); } }
  }

  // POST one step; a 401 means the traveler's sign-in has ended
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async function post(path: string, body?: Record<string, unknown>): Promise<any | null> {
    const res = await fetch(`${API_BASE}/api/${path}`, { method: "POST", headers: consoleHeaders(), credentials: "same-origin",
      ...(body ? { body: JSON.stringify(body) } : {}) });
    if (res.status === 401) { setTraveler(null); return null; }
    return res.json();
  }

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async function pollP4(job: P4Job, resumed: boolean): Promise<{ result?: any; error?: string; signedOut?: boolean }> {
    saveChat({ p4Job: job });
    const path = job.kind === "packages" ? "kai-packages" : "kai-intent";
    const [tries, wait] = job.kind === "packages" ? [120, 2000] : [60, 1500];
    try {
      let d = { status: "pending" } as { status: string; result?: unknown; error?: string };
      for (let i = 0; d.status === "pending" && i < tries; i++) {
        if (i > 0 || !resumed) await new Promise(r => setTimeout(r, wait));
        const r = await fetch(`${API_BASE}/api/${path}/${job.job_id}`, { headers: consoleHeaders(), credentials: "same-origin" });
        if (r.status === 401) { setTraveler(null); return { signedOut: true }; }
        d = await r.json();
      }
      if (d.status === "done") return { result: d.result };
      return { error: d.status === "pending" ? "Kai took too long. Please try again." : d.error };
    } finally { saveChat({ p4Job: null }); }
  }

  async function showPackages(id: string, job: P4Job, resumed = false) {
    const r = await pollP4(job, resumed);
    if (r.signedOut) return;
    if (r.error) { kaiSays(id, { content: `\u26a0\ufe0f ${r.error}` }); return; }
    const p = r.result as PackagesResult;
    kaiSays(id, { content: "", packages: p, check: p.check.passed ? "passed" : `FAILED: ${p.check.problems.join("; ")}` });
  }

  const question = (qs: string[], i: number) => `**${i + 1} of ${qs.length}.** ${qs[i]}`;
  // Up to 3 quick answers from Kai, then "Type my own" (the chat box). No answers from Kai: no chips.
  const chipsFor = (it: IntentState, i: number) => (it.options?.[i]?.length ? [...it.options[i], TYPE_OWN] : undefined);

  // Kai's questions and warnings for the request (prepare_request.clarify)
  async function showQuestions(id: string, job: P4Job, resumed = false) {
    const r = await pollP4(job, resumed);
    if (r.signedOut) return;
    if (r.error) { kaiSays(id, { content: `\u26a0\ufe0f ${r.error}` }); return; }  // still at "request": the traveler can ask again
    const it: IntentState = { stage: "answering", intentId: job.job_id, questions: r.result.questions || [], warnings: r.result.warnings || [],
      answers: [], options: r.result.options || [], topics: r.result.topics || [] };
    if (!it.questions.length) { await askContract(id, it); return; }
    const n = it.questions.length;
    if (conversation.current.id === id) setIntent(it);
    kaiSays(id, { content: `Before I search, ${n} quick check${n > 1 ? "s" : ""}.\n\n${question(it.questions, 0)}`, chips: chipsFor(it, 0) });
  }

  // The warnings, then the contract (prepare_request.draft)
  async function askContract(id: string, it: IntentState) {
    if (it.warnings.length && !it.edited) {
      const n = it.warnings.length === 1 ? "One thing" : `${it.warnings.length === 2 ? "Two" : it.warnings.length} things`;
      kaiSays(id, { content: `${n} to know before I search:\n\n${it.warnings.map(w => `- ${w}`).join("\n")}` });
    }
    setLiveLabel("Kai is writing down your trip");
    const d = await post("kai-intent/contract", { intent_id: it.intentId, answers: it.answers, extra: it.extra ?? [] });
    if (!d) return;
    if (d.status !== "pending") { if (conversation.current.id === id) setIntent(null); kaiSays(id, { content: `\u26a0\ufe0f ${d.error}` }); return; }
    await showContract(id, { kind: "contract", job_id: d.job_id, it });
  }

  async function showContract(id: string, job: P4Job, resumed = false) {
    const r = await pollP4(job, resumed);
    if (r.signedOut || conversation.current.id !== id) return;
    if (r.error) { setIntent(null); kaiSays(id, { content: `\u26a0\ufe0f ${r.error}` }); return; }
    setIntent({ ...job.it!, stage: "contract", draftId: r.result.draft_id, editIndex: undefined });
    kaiSays(id, { content: "", contract: { draft_id: r.result.draft_id, fields: r.result.contract || {} } });
  }

  // Search history > "Show packages": Kai's packages for one saved trip request, without the intent flow
  function askPackages(requestId: number, label: string) {
    if (isLoading) return;
    const id = conversation.current.id;
    const prior = messages;
    setIntent(null);
    setWizardStarted(true);
    setMessages([...prior, { role: "user", content: `Show me Kai's packages for: ${label}.` }]);
    busy("Kai is building your packages", async () => {
      const d = await post("kai-packages", { request_id: requestId });
      if (!d) { setMessages(prior); return; }
      if (d.status !== "pending") { kaiSays(id, { content: `\u26a0\ufe0f ${d.error}` }); return; }
      await showPackages(id, { kind: "packages", job_id: d.job_id });
    });
  }

  // "My trip packages": Kai asks for the trip in the traveler's own words.
  function startIntent() {
    if (isLoading) return;
    setWizardStarted(true);
    setIntent({ stage: "request", questions: [], warnings: [], answers: [] });
    setMessages(prev => [...prev, { role: "assistant", content: "Tell me about your trip in a sentence or two: where, when, who is coming, and what matters most.\n\n"
      + "Before I search, I will ask a few quick questions and tell you what the data cannot show.", suggestions: [BOB_TRIP, USE_SAVED] }]);
  }

  function intentRequest(msg: string, prior: Message[]) {
    const id = conversation.current.id;
    setMessages([...prior, { role: "user", content: msg }]);
    busy("Kai is reading your request", async () => {
      const d = await post("kai-intent", { request: msg });
      if (!d) return;
      if (d.status !== "pending") { kaiSays(id, { content: `\u26a0\ufe0f ${d.error}` }); return; }
      await showQuestions(id, { kind: "clarify", job_id: d.job_id });
    });
  }

  // One answer: ask the next question, or go on to the warnings and the contract
  // After "Edit", the answer replaces that one question's answer and the contract is drafted again.
  function intentAnswer(msg: string, prior: Message[], it: IntentState) {
    const editing = it.editIndex !== undefined;
    const answers = editing ? it.answers.map((a, i) => (i === it.editIndex ? msg : a)) : [...it.answers, msg];
    setMessages([...prior, { role: "user", content: msg }]);
    setIntent({ ...it, answers });
    if (!editing && answers.length < it.questions.length) {
      setMessages(prev => [...prev, { role: "assistant", content: question(it.questions, answers.length), chips: chipsFor(it, answers.length) }]);
      return;
    }
    const id = conversation.current.id;
    busy("Kai is writing down your trip", () => askContract(id, { ...it, answers }));
  }

  // "Edit" > one question: ask it again, with its quick answers. "Add something to my trip": ask what.
  function intentPick(msg: string, prior: Message[], it: IntentState) {
    const i = it.questions.findIndex((_, k) => pickLabel(it, k) === msg);
    setMessages([...prior, { role: "user", content: msg }]);
    if (i >= 0) {
      setIntent({ ...it, stage: "answering", editIndex: i });
      setMessages(prev => [...prev, { role: "assistant", content: it.questions[i], chips: chipsFor(it, i) }]);
    } else if (msg === ADD_MORE) {
      setIntent({ ...it, stage: "adding" });
      setMessages(prev => [...prev, { role: "assistant", content: "What do you want to add to your trip?" }]);
    } else {
      intentAdd(msg, it);  // typed instead of picking: add it to the trip
    }
  }

  function intentAdd(msg: string, it: IntentState) {
    const next = { ...it, extra: [...(it.extra ?? []), msg].slice(-3) };
    setIntent(next);
    const id = conversation.current.id;
    busy("Kai is writing down your trip", () => askContract(id, next));
  }

  // "Search now": save the request (prepare_request.save, as Kai's login), then the packages for it
  function intentConfirm() {
    if (!intent?.draftId || isLoading) return;
    const id = conversation.current.id;
    const it = intent;
    setMessages(prev => [...prev, { role: "user", content: "Search now." }]);
    setIntent(null);
    busy("Kai is saving your trip", async () => {
      const d = await post("kai-intent/confirm", { draft_id: it.draftId });
      if (!d) return;
      if (d.status !== "pending") {
        if (conversation.current.id === id) setIntent(it);  // the card's buttons come back, to try again
        kaiSays(id, { content: `\u26a0\ufe0f ${d.error}` });
        return;
      }
      setSavedTripsKey(k => k + 1);  // Search history shows the new one
      if (d.check && d.check !== "passed") kaiSays(id, { content: "The request did not pass its check, so every search uses your whole sentence and no filters apply." });
      setLiveLabel("Kai is building your packages");
      await showPackages(id, { kind: "packages", job_id: d.job_id });
    });
  }

  // "Edit": pick what to change, one earlier answer or something to add. The other answers are kept.
  // If Kai had no questions, there is only "Add something to my trip".
  function intentChange() {
    if (!intent || isLoading) return;
    const it: IntentState = { ...intent, stage: "pick", draftId: undefined, editIndex: undefined, edited: true };
    setIntent(it);
    setMessages(prev => [...prev, { role: "user", content: "Edit." },
      { role: "assistant", content: "What do you want to change?", chips: [...it.questions.map((_, i) => pickLabel(it, i)), ADD_MORE] }]);
  }

  function startWizard() {
    setWizardStarted(true);
    setIntent(null);
    askKai("Hello! I want to plan a trip.", []);
  }

  function sendMessage(text?: string) {
    const msg = (text ?? input).trim();
    if (!msg || isLoading) return;
    setInput("");
    if (intent?.stage === "request") {
      if (msg === USE_SAVED) { setIntent(null); switchTab("Search history"); return; }
      intentRequest(msg, messages);
    } else if (intent?.stage === "answering") {
      intentAnswer(msg, messages, intent);
    } else if (intent?.stage === "pick") {
      intentPick(msg, messages, intent);
    } else if (intent?.stage === "adding") {
      setMessages([...messages, { role: "user", content: msg }]);
      intentAdd(msg, intent);
    } else {
      setIntent(null);  // typing instead of using the contract buttons leaves the intent flow
      askKai(msg, messages);
    }
  }

  const inputCls = "w-full pl-11 pr-4 py-3 border-2 border-slate-200 rounded-xl text-base focus:outline-none focus:border-indigo-400 transition-colors";
  const plainInput = "flex-1 px-4 py-3 border-2 border-slate-200 rounded-xl text-base focus:outline-none focus:border-indigo-400";
  const dateInput = "px-4 py-3 border-2 border-slate-200 rounded-xl text-base text-slate-600 focus:outline-none focus:border-indigo-400";
  const btnCls = "px-6 py-3 bg-gradient-to-r from-indigo-500 to-purple-600 text-white rounded-xl text-base font-semibold hover:shadow-lg transition-all disabled:opacity-50";

  const inTrip = false;
  const cardKind: SearchTab = activeTab as SearchTab;
  // Map the current tab to the trip component it contributes (Destinations is
  // browse-only and adds nothing to the itinerary).
  const tabComponent: Component | null =
    activeTab === "Flights" ? "Flights" :
    activeTab === "Hotels" ? "Hotels" :
    activeTab === "Activities" ? "Activities" :
    activeTab === "Cars" ? "Cars" : null;
  // Contextual bundle suggestions per tab (Expedia-style "+ Add ...").
  function addLinks(tab: Tab): Tab[] {
    if (tab === "Destinations") return ["Flights", "Hotels", "Cars"];
    if (tab === "Flights") return ["Hotels", "Cars"];
    if (tab === "Hotels") return ["Flights", "Activities"];
    if (tab === "Activities") return ["Hotels", "Cars"];
    if (tab === "Cars") return ["Flights", "Hotels"];
    return [];
  }

  // The search form for a given component (reused by standalone tabs + Plan Trip).
  function FlightsForm() {
    return (
      <div className="flex flex-col gap-3">
        <div className="flex gap-4 text-sm font-medium text-slate-600">
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input type="radio" name="tripType" className="accent-indigo-500"
              checked={tripType === "round"} onChange={() => setTripType("round")} /> Round-trip
          </label>
          <label className="flex items-center gap-1.5 cursor-pointer">
            <input type="radio" name="tripType" className="accent-indigo-500"
              checked={tripType === "oneway"} onChange={() => setTripType("oneway")} /> One-way
          </label>
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <datalist id="atlas-airports">
            {AIRPORTS.map(([city, code]) => <option key={code} value={`${city} (${code})`} />)}
          </datalist>
          <input type="text" list="atlas-airports" value={flightFrom} onChange={e => setFlightFrom(e.target.value)}
            onKeyDown={e => e.key === "Enter" && runSearch("Flights")}
            placeholder="From: city, country or airport (e.g. Sydney, SYD)" className={plainInput} />
          <input type="text" list="atlas-airports" value={flightTo} onChange={e => setFlightTo(e.target.value)}
            onKeyDown={e => e.key === "Enter" && runSearch("Flights")}
            placeholder="To: city, country or airport (e.g. Japan, HND)" className={plainInput} />
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <label className="flex items-center gap-2 text-sm text-slate-500">
            <Calendar className="w-4 h-4 text-slate-400" /> Departure
            <input type="date" value={flightDate} onChange={e => setFlightDate(e.target.value)} className={dateInput} />
          </label>
          {tripType === "round" && (
            <label className="flex items-center gap-2 text-sm text-slate-500">
              Return
              <input type="date" value={flightReturn} min={flightDate || undefined} onChange={e => setFlightReturn(e.target.value)} className={dateInput} />
            </label>
          )}
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <select value={cabinClass} onChange={e => setCabinClass(e.target.value)} className={dateInput}>
            <option value="">Any class</option>
            <option value="Economy">Economy</option>
            <option value="Business">Business</option>
            <option value="First">First</option>
          </select>
          <select value={passengers} onChange={e => setPassengers(Number(e.target.value))} className={dateInput}>
            {[1,2,3,4,5,6].map(n => <option key={n} value={n}>{n} passenger{n>1?"s":""}</option>)}
          </select>
          <button onClick={() => runSearch("Flights")} disabled={searching} className={`${btnCls} sm:ml-auto`}>Search flights</button>
        </div>
      </div>
    );
  }
  function HotelsForm() {
    return (
      <div className="flex flex-col gap-3">
        <div className="relative">
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
          <input type="text" value={hotelDest} onChange={e => setHotelDest(e.target.value)}
            onKeyDown={e => e.key === "Enter" && runSearch("Hotels")}
            placeholder="City or amenity (e.g. Bali, Paris, beachfront, spa)" className={inputCls} />
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <label className="flex items-center gap-2 text-sm text-slate-500">
            <Calendar className="w-4 h-4 text-slate-400" /> Check-in
            <input type="date" value={hotelCheckin} onChange={e => setHotelCheckin(e.target.value)} className={dateInput} />
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-500">
            Check-out
            <input type="date" value={hotelCheckout} onChange={e => setHotelCheckout(e.target.value)} className={dateInput} />
          </label>
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <select value={rooms} onChange={e => setRooms(Number(e.target.value))} className={dateInput}>
            {[1,2,3,4].map(n => <option key={n} value={n}>{n} room{n>1?"s":""}</option>)}
          </select>
          <select value={guests} onChange={e => setGuests(Number(e.target.value))} className={dateInput}>
            {[1,2,3,4,5,6,7,8].map(n => <option key={n} value={n}>{n} guest{n>1?"s":""}</option>)}
          </select>
          <button onClick={() => runSearch("Hotels")} disabled={searching} className={`${btnCls} sm:ml-auto`}>Search hotels</button>
        </div>
      </div>
    );
  }
  function ActivitiesForm() {
    return (
      <div className="flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
          <input type="text" value={actQ} onChange={e => setActQ(e.target.value)}
            onKeyDown={e => e.key === "Enter" && runSearch("Activities")}
            placeholder="Try: diving, hiking, cooking, wine, safari, museum..." className={inputCls} />
        </div>
        <button onClick={() => runSearch("Activities")} disabled={searching} className={btnCls}>Search</button>
      </div>
    );
  }
  function CarsForm() {
    return (
      <div className="flex flex-col gap-3">
        <div className="relative">
          <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
          <input type="text" value={carLoc} onChange={e => setCarLoc(e.target.value)}
            onKeyDown={e => e.key === "Enter" && runSearch("Cars")}
            placeholder="Pick-up city (e.g. Bali, Barcelona, Cape Town)" className={inputCls} />
        </div>
        <div className="flex flex-col sm:flex-row gap-3">
          <select value={carType} onChange={e => setCarType(e.target.value)} className={dateInput}>
            <option value="">Any type</option>
            {["Economy","Compact","SUV","Luxury","Van"].map(t => <option key={t} value={t}>{t}</option>)}
          </select>
          <select value={carSeats} onChange={e => setCarSeats(Number(e.target.value))} className={dateInput}>
            {[1,2,4,5,7,8].map(n => <option key={n} value={n}>{n}+ seats</option>)}
          </select>
          <button onClick={() => runSearch("Cars")} disabled={searching} className={`${btnCls} sm:ml-auto`}>Search cars</button>
        </div>
      </div>
    );
  }

  return (
    <main className="min-h-screen flex flex-col" style={{ ["--chat-w" as string]: `${chatW}px` }}>
      <Header />
      <div className="flex-1 flex flex-col lg:grid lg:grid-cols-[1fr_var(--chat-w)] min-h-0 overflow-hidden">
        {/* Left: Search */}
        <div className="flex-1 p-4 sm:p-6 lg:p-8 overflow-y-auto">
          <div className="flex items-center gap-6 bg-gradient-to-r from-indigo-50 to-amber-50 border border-slate-200 rounded-2xl p-4 sm:p-5 mb-6">
            <div className="flex-1">
              <h2 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight mb-1">Where to next?</h2>
              <p className="text-slate-600 text-base">
                Search live travel inventory &mdash; destinations, flights, hotels &amp; activities &mdash; powered by SQL Server.
              </p>
            </div>
            <Scene kind="beach" seed="atlas-home" className="hidden sm:block w-56 md:w-64 rounded-xl shadow-sm" />
          </div>

          {/* Tabs */}
          <div className="flex gap-0 border-b-2 border-slate-200 mb-5 overflow-x-auto">
            {(["Destinations", "Flights", "Hotels", "Activities", "Cars", "Search history"] as Tab[]).map(tab => (
              <button key={tab} onClick={() => switchTab(tab)}
                className={`px-5 py-2.5 text-base font-semibold border-b-2 -mb-[2px] whitespace-nowrap transition-colors ${activeTab === tab ? "border-indigo-500 text-indigo-600" : "border-transparent text-slate-500 hover:text-slate-700"}`}>
                {tab}
              </button>
            ))}
          </div>

          {activeTab === "Search history" && (
            <SavedTrips key={savedTripsKey} signedIn={!!traveler} busy={isLoading} onShow={askPackages} />
          )}

          {/* Search bar */}
          {activeTab !== "Search history" && (<>
          <div className="bg-white border border-slate-200 rounded-xl p-4 mb-4 space-y-3">
            {(activeTab === "Destinations") && (
              <div className="flex flex-col sm:flex-row gap-3">
                <div className="relative flex-1">
                  <Search className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
                  <input type="text" value={destQ} onChange={e => setDestQ(e.target.value)}
                    onKeyDown={e => e.key === "Enter" && runSearch("Destinations")}
                    placeholder="Try: beach, skiing, northern lights, temples, wine, safari..." className={inputCls} />
                </div>
                <button onClick={() => runSearch("Destinations")} disabled={searching} className={btnCls}>Search</button>
              </div>
            )}
            {activeTab === "Destinations" && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs font-semibold text-slate-500 mr-1">{SAVED_SEARCH_ROWS[0].label}:</span>
                {SAVED_SEARCH_ROWS[0].searches.map(q => (
                  <button key={q} type="button" onClick={() => { setDestQ(q); runSearch("Destinations", q); }} disabled={searching}
                    className="text-xs text-indigo-700 border border-indigo-200 rounded-full px-2.5 py-0.5 hover:bg-indigo-50">{q}</button>
                ))}
                <MoreToTry disabled={searching} onPick={q => { setDestQ(q); runSearch("Destinations", q); }} />
              </div>
            )}
            {activeTab !== "Destinations" && activeTab !== "Plan Trip" && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm text-slate-500">Saved searches:</span>
                {SAVED_BY_TAB[activeTab as keyof typeof SAVED_BY_TAB].map(f => (
                  <button key={f.label} type="button" onClick={() => applySaved(activeTab as keyof typeof SAVED_BY_TAB, f)} disabled={searching}
                    className="text-sm text-indigo-700 border border-indigo-200 rounded-full px-3 py-1 hover:bg-indigo-50">{f.label}</button>
                ))}
              </div>
            )}
            {activeTab === "Flights" && FlightsForm()}
            {activeTab === "Hotels" && HotelsForm()}
            {activeTab === "Activities" && ActivitiesForm()}
            {activeTab === "Cars" && CarsForm()}

            {/* "+ Add" links to build the rest of the trip */}
            <div className="flex flex-wrap gap-3">
              {addLinks(activeTab).map(t => (
                <button key={t} onClick={() => switchTab(t)}
                  className="text-xs font-semibold text-indigo-600 hover:text-indigo-800 flex items-center gap-1">
                  <Plus className="w-3 h-3" /> Add {t === "Flights" ? "a flight" : t === "Hotels" ? "a hotel" : t === "Cars" ? "a car" : "activities"}
                </button>
              ))}
            </div>

            <div className="flex items-center gap-2 text-sm text-slate-500">
              {searching ? <><Loader2 className="w-3 h-3 animate-spin" /> Searching...</>
                : searchErr ? <span className="text-red-500">Error: {searchErr}</span>
                : hint === "" ? null
                : hint ? <span className="text-amber-700">{hint}</span>
                : <MetaLine count={meta.count} ms={meta.ms} source={meta.source} />}
            </div>
          </div>

          {/* Current trip / package (persistent once items are added) */}
          {trip.length > 0 && <TripCart items={trip} total={tripTotal} onRemove={removeFromTrip} onClear={() => setTrip([])} />}

          {/* Results */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {results.map((r, i) => (
              <ResultCard key={i} tab={cardKind} r={r}
                onAdd={tabComponent ? () => addToTrip(tabComponent, r) : undefined} />
            ))}
            {!searching && results.length === 0 && !searchErr && hint === "" && activeTab === "Destinations" && (
              <div className="sm:col-span-2">
                <h3 className="text-lg font-bold text-slate-900 mb-3">Popular destinations</h3>
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  {POPULAR.map(d => (
                    <button key={d.name} type="button" onClick={() => { setDestQ(d.name); runSearch("Destinations", d.name); }}
                      className="group text-left bg-white border border-slate-200 rounded-xl overflow-hidden hover:shadow-md hover:border-indigo-200 transition-all">
                      <Scene kind={sceneFor(d.name, d.note)} seed={d.name} className="w-full" />
                      <div className="px-3 py-2">
                        <div className="font-semibold text-slate-900 text-sm">{d.name}</div>
                        <div className="text-xs text-slate-500">{d.note}</div>
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {!searching && results.length === 0 && !searchErr && hint === null && (
              <div className="text-base text-slate-400">No results &mdash; try a different search.</div>
            )}
          </div>
          </>)}
        </div>

        {/* Right: Chat */}
        <div className="relative bg-white border-t lg:border-t-0 lg:border-l border-slate-200 flex flex-col h-[300px] lg:h-auto">
          {/* Drag this edge to make the chat wider or narrower; double-click to reset */}
          <div onMouseDown={startResize} onDoubleClick={() => saveChatW(420)} title="Drag to resize the chat. Double-click to reset"
            role="separator" aria-orientation="vertical" aria-label="Resize chat"
            className="hidden lg:block absolute left-0 top-0 h-full w-2 -ml-1 cursor-col-resize z-20 hover:bg-indigo-200/60 active:bg-indigo-300/70" />
          {record && (
            <div className="absolute inset-x-3 bottom-20 z-10 bg-white border border-slate-300 shadow-xl rounded-xl p-4 max-h-[60%] overflow-y-auto" role="dialog" aria-label={`Record ${record.id}`}>
              <div className="flex items-center justify-between mb-2">
                <div>
                  <div className="text-sm font-bold text-slate-900">{record.id}</div>
                  {record.database && <div className="text-xs text-slate-500">{record.database} database, the row Kai cited</div>}
                </div>
                <button onClick={() => setRecord(null)} className="text-slate-400 hover:text-slate-700 text-lg leading-none" aria-label="Close">&times;</button>
              </div>
              {!record.fields && !record.error && !record.note && <div className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="w-3 h-3 animate-spin" /> Reading&hellip;</div>}
              {record.error && <div className="text-sm text-red-600">{record.error}</div>}
              {record.note && <div className="text-sm text-slate-600">{record.note}</div>}
              {record.fields && (
                <table className="text-xs w-full">
                  <tbody>
                    {Object.entries(record.fields).filter(([k]) => k !== "destination_id").map(([k, v]) => (
                      <tr key={k} className="border-b border-slate-50 last:border-0 align-top">
                        <td className="py-1 pr-3 text-slate-500 whitespace-nowrap">{k}</td>
                        <td className="py-1 text-slate-800 break-words">{String(v ?? "")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          )}
          <div className="p-4 border-b border-slate-100">
            <h3 className="text-lg font-bold text-slate-900 flex items-center gap-2 whitespace-nowrap">
              <span className="w-2.5 h-2.5 shrink-0 rounded-full bg-emerald-400 animate-pulse" />
              <span>
                Meet Your Travel Planner:{" "}
                <span className="font-extrabold uppercase tracking-wide bg-gradient-to-r from-indigo-600 to-purple-600 bg-clip-text text-transparent">
                  Agent Kai
                </span>
              </span>
            </h3>
            <p className="text-sm text-slate-600 mt-2 leading-relaxed">
              Agent Kai specializes in seamless island getaways, coastal escapes, and effortless global itineraries.
              Whether you are chasing hidden beaches, luxury resorts, or last-minute flight deals, Kai navigates the
              details so you can simply show up and explore.
            </p>
            {traveler && (
              <div className="flex flex-wrap items-center justify-between gap-2 mt-3 text-sm">
                <span className="text-slate-600">Signed in as <b className="text-slate-900">{traveler.charAt(0).toUpperCase() + traveler.slice(1)}</b></span>
                <span className="flex items-center gap-3">
                  <button type="button" onClick={signOut} className="text-slate-500 hover:text-indigo-700">Sign out</button>
                </span>
              </div>
            )}
            {traveler && (
              <div className="grid grid-cols-2 gap-2 mt-3" role="group" aria-label="Kai's trip packages">
                <button type="button" onClick={startIntent} disabled={isLoading}
                  className="inline-flex items-center justify-center gap-2 bg-gradient-to-r from-indigo-500 to-purple-600 text-white hover:from-indigo-600 hover:to-purple-700 font-semibold rounded-xl shadow-sm hover:shadow-md transition-all disabled:opacity-40 px-3 py-2 text-sm">
                  <Sparkles className="w-4 h-4" aria-hidden="true" />Find Trip Packages</button>
                <button type="button" onClick={() => switchTab("Search history")} aria-pressed={activeTab === "Search history"}
                  className={`inline-flex items-center justify-center gap-2 bg-gradient-to-r from-indigo-500 to-purple-600 text-white hover:from-indigo-600 hover:to-purple-700 font-semibold rounded-xl shadow-sm hover:shadow-md transition-all px-3 py-2 text-sm ${activeTab === "Search history" ? "ring-2 ring-indigo-300 ring-offset-1" : ""}`}>
                  <ClipboardList className="w-4 h-4" aria-hidden="true" />Search history</button>
              </div>
            )}
            {traveler && wizardStarted && (
              <div className="flex items-center justify-between mt-3">
                <label className="flex items-center gap-2 text-sm text-slate-600 cursor-pointer select-none">
                  <input type="checkbox" role="switch" checked={showTools} onChange={e => setShowTools(e.target.checked)} className="accent-indigo-500" />
                  Show tool calls
                </label>
                <span className="flex items-center gap-4">
                  <button onClick={newConversation} className="inline-flex items-center gap-1.5 text-sm font-medium text-indigo-600 hover:text-indigo-800">
                    <RotateCcw className="w-3.5 h-3.5" /> New conversation
                  </button>
                </span>
              </div>
            )}
          </div>
          <div className="flex-1 overflow-y-auto p-4 space-y-3">
            {traveler === undefined ? (
              <div className="flex items-center justify-center gap-2 text-sm text-slate-400 pt-6"><Loader2 className="w-4 h-4 animate-spin" /> Checking your sign-in&hellip;</div>
            ) : traveler === null ? (
              <div className="pt-2"><TravelerSignIn onSignedIn={u => { newConversation(); setTraveler(u); }} /></div>
            ) : !wizardStarted ? (
              <div className="flex flex-col items-center text-center px-4 pt-4">
                <div className="bg-gradient-to-br from-indigo-500 to-purple-600 rounded-full p-4 mb-4"><Sparkles className="w-8 h-8 text-white" /></div>
                <h3 className="text-xl font-bold text-slate-800 mb-2">Plan Your Dream Trip</h3>
                <p className="text-sm text-slate-500 mb-5">Kai will guide you step by step &mdash; destination, flights, hotels, activities, and booking.</p>
                <div className="flex flex-wrap justify-center gap-3">
                  <button onClick={startWizard} className="bg-gradient-to-r from-indigo-500 to-purple-600 text-white px-6 py-3 rounded-full text-base font-semibold hover:shadow-lg transition-all hover:scale-105">{"\u2708\ufe0f"} Start Planning My Trip</button>
                  <button onClick={startIntent} className="inline-flex items-center gap-2 bg-gradient-to-r from-indigo-500 to-purple-600 text-white hover:from-indigo-600 hover:to-purple-700 px-6 py-3 rounded-full text-base font-semibold hover:shadow-lg transition-all hover:scale-105"><Sparkles className="w-4 h-4" aria-hidden="true" />Find Trip Packages</button>
                </div>
              </div>
            ) : (
              <>
                {messages.map((msg, i) => (
                  <div key={i} className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}>
                    {msg.role === "assistant" && showTools && msg.steps && msg.steps.length > 0 && (
                      <div className="max-w-[85%] mb-1.5"><ToolChips steps={msg.steps} /></div>
                    )}
                    <div className={`max-w-[85%] px-4 py-2.5 rounded-2xl text-sm leading-relaxed ${msg.role === "user" ? "bg-[#F3F4F6] text-slate-900 rounded-br-md" : "bg-[#FFFFFF] text-slate-800 rounded-bl-md border border-[#F3F4F6] border-l-4 border-l-indigo-500 shadow-sm"}`}>
                      {msg.role === "assistant" && <div className="text-xs font-semibold text-slate-800 mb-1 flex items-center gap-1.5"><span className="w-1.5 h-1.5 rounded-full bg-indigo-500" aria-hidden="true" />Kai - Your travel planner</div>}
                      {msg.role === "user" ? <div className="whitespace-pre-wrap">{msg.content}</div>
                        : msg.blocked ? <BlockedNotice kind={msg.blocked} text={msg.content} />
                        : msg.packages ? <KaiPackages result={msg.packages} onCite={openRecord} />
                        : msg.contract ? <ContractCard contract={msg.contract} onSearch={intentConfirm} onChange={intentChange}
                            active={i === messages.length - 1 && !isLoading && intent?.stage === "contract" && intent.draftId === msg.contract.draft_id} />
                        : msg.claims && msg.claims.length > 0 ? <KaiClaims claims={msg.claims} onCite={openRecord} onAsk={i === messages.length - 1 && !isLoading ? sendMessage : undefined} />
                        : <KaiAnswer text={msg.content} onCite={openRecord} onBook={bookPackage} />}
                      {msg.check && !msg.blocked && msg.claims && msg.claims.length > 0 && (
                        <CheckBadge kind="Claim check" check={msg.check} passed={claimSummary(msg.claims)} />
                      )}
                      {msg.check && msg.packages && (
                        <CheckBadge kind="Claim check" check={msg.check} passed={`${msg.packages.check.citations} citations, each row checked in code`} />
                      )}
                      {msg.check && !msg.blocked && !msg.packages && !(msg.claims && msg.claims.length > 0) && (
                        <CheckBadge kind="Citation check" check={msg.check} passed="every fact cites a record" />
                      )}
                    </div>
                    {msg.role === "assistant" && msg.plan && i === lastPlanIndex(messages) && hasPlanItems(msg.plan) && (
                      <div className="mt-2 max-w-[85%] w-full"><TripPlan key={[msg.plan.flight, msg.plan.stay, msg.plan.car].join(",")} plan={msg.plan} onCite={openRecord} onBook={bookPackage} /></div>
                    )}
                    {msg.role === "assistant" && i === messages.length - 1 && messages[i - 1]?.content.startsWith("Hello! I want to plan a trip") && !isLoading && msg.suggestions && msg.suggestions.length > 0 && (
                      <div className="mt-2 max-w-[85%] w-full"><TripBuilder onAsk={sendMessage} /></div>
                    )}
                    {msg.role === "assistant" && i === messages.length - 1 && !isLoading && msg.suggestions && msg.suggestions.length > 0 && (
                      <div className="flex flex-col gap-1.5 mt-2 max-w-[85%]">
                        {msg.suggestions.map(q => (
                          <button key={q} onClick={() => sendMessage(q)} className="text-left text-sm border border-indigo-200 text-indigo-700 rounded-xl px-3 py-2 hover:bg-indigo-50">{q}</button>
                        ))}
                      </div>
                    )}
                    {msg.role === "assistant" && i === messages.length - 1 && !isLoading && msg.chips && msg.chips.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 mt-2 max-w-[85%]" aria-label="Quick replies">
                        {msg.chips.map(c => c === TYPE_OWN ? (
                          <button key={c} type="button" onClick={() => inputRef.current?.focus()} className="text-sm border border-dashed border-slate-300 text-slate-600 rounded-full px-3 py-1 hover:bg-slate-50">{c}</button>
                        ) : (
                          <button key={c} type="button" onClick={() => sendMessage(c)} className={`text-sm rounded-full px-3 py-1 border ${c === ADD_MORE ? "border-dashed border-indigo-300 text-indigo-700 hover:bg-indigo-50" : "border-indigo-200 bg-indigo-50 text-indigo-800 hover:bg-indigo-100"}`}>{c}</button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
                {isLoading && (
                  <div className="space-y-1.5" aria-label="Progress">
                    <LiveProgress steps={liveSteps} start={liveStart} showTools={showTools} label={liveLabel} />
                  </div>
                )}
                <div ref={messagesEndRef} />
              </>
            )}
          </div>
          <div className="p-4 border-t border-slate-100 flex gap-2">
            <input ref={inputRef} type="text" value={input} onChange={e => setInput(e.target.value)} onKeyDown={e => e.key === "Enter" && sendMessage()}
              placeholder={intent?.stage === "answering" ? "Type your answer..." : intent?.stage === "request" ? "Describe your trip..."
                : intent?.stage === "pick" || intent?.stage === "adding" ? "Type what to add to your trip..." : messages.length > 1 ? "Ask a follow-up..." : "Plan my trip..."} className="flex-1 px-4 py-2.5 border-2 border-slate-200 rounded-xl text-base focus:outline-none focus:border-indigo-400" />
            <button onClick={() => sendMessage()} disabled={isLoading || !input.trim()} className="p-2.5 bg-indigo-500 text-white rounded-xl hover:bg-indigo-600 disabled:opacity-40 transition-colors"><Send className="w-4 h-4" /></button>
          </div>
        </div>
      </div>
    </main>
  );
}

// "6 results · 142ms · TravelAI.usp_App_SearchDestinations (fuzzy + full-text + vector, RRF)"
// shown as a count, a timing chip, the procedure name and one colored chip per search.
const METHOD_CLS: [RegExp, string][] = [
  [/fuzzy/i, "bg-amber-50 border-amber-200 text-amber-800"],
  [/full-?text/i, "bg-sky-50 border-sky-200 text-sky-800"],
  [/vector|meaning/i, "bg-violet-50 border-violet-200 text-violet-800"],
  [/graph/i, "bg-emerald-50 border-emerald-200 text-emerald-800"],
  [/rrf/i, "bg-indigo-50 border-indigo-200 text-indigo-800"],
];
// "More to try": one colored group per search, the same colors as the "Found by" chips.
const TRY_STYLE: Record<string, { head: string; chip: string; dot: string }> = {
  Fuzzy: { head: "text-amber-700 bg-amber-50", chip: "border-amber-300 hover:bg-amber-50", dot: "bg-amber-400" },
  "Full-text": { head: "text-sky-700 bg-sky-50", chip: "border-sky-300 hover:bg-sky-50", dot: "bg-sky-400" },
  Meaning: { head: "text-violet-700 bg-violet-50", chip: "border-violet-300 hover:bg-violet-50", dot: "bg-violet-400" },
};
function MoreToTry({ disabled, onPick }: { disabled?: boolean; onPick: (q: string) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  return (
    <div ref={ref} className="relative">
      <button type="button" disabled={disabled} onClick={() => setOpen(!open)} aria-expanded={open}
        className="inline-flex items-center gap-1 text-xs font-semibold text-white rounded-full px-3 py-0.5 bg-gradient-to-r from-indigo-500 via-purple-500 to-pink-500 shadow-sm hover:shadow-md hover:brightness-110 transition-all disabled:opacity-50">
        <Sparkles className="w-3 h-3" aria-hidden="true" />More to try {open ? "\u25b4" : "\u25be"}
      </button>
      {open && (
        <div role="listbox" className="absolute left-0 top-full mt-1 z-30 w-64 bg-white border border-slate-200 rounded-lg shadow-lg py-1 text-xs">
          {SAVED_SEARCH_ROWS.slice(1).map(r => {
            const [name, what] = r.label.split(":").map(t => t.trim());
            const st = TRY_STYLE[name] ?? TRY_STYLE.Meaning;
            return (
              <div key={r.label} role="group" aria-label={r.label}>
                <div className={`flex items-center gap-1.5 px-2.5 py-1 font-bold ${st.head}`}>
                  <span className={`w-1.5 h-1.5 rounded-full ${st.dot}`} aria-hidden="true" />{name}
                  <span className="font-normal text-slate-500">{what}</span>
                </div>
                {r.searches.map(q => (
                  <button key={q} type="button" role="option" aria-selected={false} onClick={() => { setOpen(false); onPick(q); }}
                    className={`block w-full text-left pl-5 pr-2.5 py-1 text-slate-700 border-l-2 ml-2.5 ${st.chip}`}>{q}</button>
                ))}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function MetaLine({ count, ms, source }: { count?: number; ms?: number | null; source?: string }) {
  const m = source?.match(/^\s*([^(]+?)\s*(?:\((.*)\))?\s*$/);
  const proc = m?.[1] ?? source;
  const methods = (m?.[2] ?? "").split(/[+,]/).map(t => t.trim()).filter(Boolean);
  return (
    <span className="flex flex-wrap items-center gap-2">
      <span className="font-semibold text-slate-800">{count ?? 0} result{count === 1 ? "" : "s"}</span>
      {ms != null && <span className="inline-flex items-center gap-1 text-xs px-2 py-0.5 rounded-full bg-slate-100 text-slate-600"><Clock className="w-3 h-3" />{ms} ms</span>}
      {proc && <code className="text-xs px-2 py-0.5 rounded-md bg-slate-900 text-slate-100 font-mono">{proc}</code>}
      {methods.map(t => (
        <span key={t} className={`text-xs px-2 py-0.5 rounded-md border font-medium ${(METHOD_CLS.find(([re]) => re.test(t)) ?? [null, "bg-slate-50 border-slate-200 text-slate-700"])[1]}`}>{t}</span>
      ))}
    </span>
  );
}

function Tag({ children }: { children: ReactNode }) {
  if (children == null || children === "") return null;
  return <span className="text-xs px-2 py-0.5 bg-slate-100 border border-slate-200 rounded text-slate-600">{children}</span>;
}

function Price({ children }: { children: ReactNode }) {
  return <span className="text-xs px-2 py-0.5 bg-emerald-50 border border-emerald-200 rounded text-emerald-700 font-medium">{children}</span>;
}

function TagList({ tags, max = 4 }: { tags?: string; max?: number }) {
  if (!tags) return null;
  const items = tags.split(",").map(t => t.trim()).filter(Boolean).slice(0, max);
  return <div className="flex gap-1.5 flex-wrap mt-2">{items.map((t, i) => <Tag key={i}>{t}</Tag>)}</div>;
}

// '"barcelna" ~ "barcelona" (98)' -> 'the typed "barcelna" matches "barcelona" (Jaro-Winkler similarity 98 of 100)'
function fuzzyText(m?: string) {
  const x = m?.match(/^\s*"(.+?)"\s*~\s*"(.+?)"\s*\((\d+(?:\.\d+)?)\)\s*$/);
  return x ? `the typed "${x[1]}" matches "${x[2]}" (Jaro-Winkler similarity ${x[3]} of 100)` : (m ?? "");
}

// Which search found a destination, exactly as usp_App_SearchDestinations returned it:
// its rank in each search, the evidence that search used, and the fused RRF score.
function FoundBy({ r }: { r: Row }) {
  const found = [
    r.fuzzy_rank != null && { k: "fuzzy", label: `Fuzzy #${r.fuzzy_rank}`, ev: fuzzyText(r.fuzzy_match), cls: "bg-amber-50 border-amber-200 text-amber-800" },
    r.fulltext_rank != null && { k: "ft", label: `Full-text #${r.fulltext_rank}`, ev: r.fulltext_words ? `matched the words ${r.fulltext_words}` : "", cls: "bg-sky-50 border-sky-200 text-sky-800" },
    r.vector_rank != null && { k: "vec", label: `Meaning #${r.vector_rank}`, ev: r.cosine_distance != null ? `close in meaning to the request: cosine distance ${r.cosine_distance.toFixed(2)} (0 means the same meaning; lower is closer)` : "", cls: "bg-violet-50 border-violet-200 text-violet-800" },
  ].filter(Boolean) as { k: string; label: string; ev?: string; cls: string }[];
  if (!found.length) return null;
  // One line says which searches found it; "Why it was picked" opens the evidence each one used.
  return (
    <details className="mb-1.5 text-xs group">
      <summary className="flex flex-wrap items-center gap-1.5 cursor-pointer list-none">
        <span className="text-slate-500">Found by</span>
        {found.map(f => (
          <span key={f.k} className={`rounded-md px-2 py-0.5 border font-medium ${f.cls}`}>{f.label}</span>
        ))}
        <span className="text-indigo-600 group-open:hidden">▸ Why it was picked</span>
        <span className="text-indigo-600 hidden group-open:inline">▾ Why it was picked</span>
      </summary>
      <ul className="mt-1.5 rounded-lg border border-indigo-200 bg-indigo-50/60 p-2 space-y-1 text-indigo-950">
        {found.map(f => (
          <li key={f.k} className="flex items-start gap-2">
            <span className={`shrink-0 w-24 text-center rounded-md px-2 py-0.5 border font-medium ${f.cls}`}>{f.label}</span>
            <span className="pt-0.5">{f.ev || "found it"}</span>
          </li>
        ))}
        {r.rrf_score != null && (
          <li className="flex items-start gap-2">
            <span className="shrink-0 w-24 text-center rounded-md px-2 py-0.5 border font-medium bg-indigo-50 border-indigo-200 text-indigo-800">RRF {r.rrf_score.toFixed(4)}</span>
            <span className="pt-0.5">each search that found it adds 1 / (60 + its rank)</span>
          </li>
        )}
      </ul>
    </details>
  );
}

function ResultCard({ tab, r, onAdd }: { tab: SearchTab; r: Row; onAdd?: () => void }) {
  let body: ReactNode;
  if (tab === "Destinations") {
    body = (
      <>
        <div className="flex items-start justify-between">
          <h4 className="font-bold text-slate-900 mb-1.5 flex items-center gap-1.5"><MapPin className="w-4 h-4 text-indigo-500" />{r.title}{r.country ? `, ${r.country}` : ""}</h4>
          {r.score != null && <Tag>{`Popularity ${r.score}`}</Tag>}
        </div>
        <FoundBy r={r} />
        <p className="text-sm text-slate-500 leading-relaxed mb-1 line-clamp-3">{r.snippet}</p>
        <div className="flex gap-1.5 flex-wrap mt-2"><Tag>{r.climate}</Tag><Tag>{r.season}</Tag><Tag>{r.continent}</Tag></div>
        <TagList tags={r.tags} />
      </>
    );
  } else if (tab === "Flights") {
    body = (
      <>
        {r.leg && <span className={`inline-block text-xs font-semibold uppercase tracking-wide px-2 py-0.5 rounded mb-2 ${r.leg === "Return" ? "bg-emerald-100 text-emerald-700" : "bg-indigo-100 text-indigo-700"}`}>{r.leg}</span>}
        <div className="flex items-start justify-between">
          <h4 className="font-bold text-slate-900 mb-1.5 flex items-center gap-1.5"><Plane className="w-4 h-4 text-indigo-500" />{r.airline} {r.flightNumber}</h4>
          {r.price != null && <Price>${r.price}</Price>}
        </div>
        <p className="text-base text-slate-700 font-medium mb-1">{r.origin}{r.originCode ? ` (${r.originCode})` : ""} &rarr; {r.destination}{r.destinationCode ? ` (${r.destinationCode})` : ""}</p>
        <div className="flex items-center gap-2 text-sm text-slate-500 mb-2">
          <Calendar className="w-3 h-3" />{r.departDate}
          {r.departTime && <><Clock className="w-3 h-3 ml-1" />{r.departTime}{r.arriveTime ? ` - ${r.arriveTime}` : ""}</>}
        </div>
        <div className="flex gap-1.5 flex-wrap"><Tag>{r.aircraft}</Tag><Tag>{r.seats != null ? `${r.seats} seats left` : null}</Tag>{r.durationMinutes != null && <Tag>{`${Math.floor(r.durationMinutes/60)}h ${r.durationMinutes%60}m`}</Tag>}</div>
      </>
    );
  } else if (tab === "Hotels") {
    body = (
      <>
        <div className="flex items-start justify-between">
          <h4 className="font-bold text-slate-900 mb-1.5 flex items-center gap-1.5"><Hotel className="w-4 h-4 text-indigo-500" />{r.name}</h4>
          {r.price != null && <Price>${r.price}/night</Price>}
        </div>
        <p className="text-sm text-slate-500 mb-1">{r.city}{r.country ? `, ${r.country}` : ""}</p>
        <div className="flex items-center gap-2 mb-1">
          <span className="text-amber-500 text-sm flex items-center">{"\u2605".repeat(r.stars || 0)}<span className="text-slate-300">{"\u2605".repeat(Math.max(0, 5 - (r.stars || 0)))}</span></span>
          {r.review != null && <span className="text-sm text-slate-500 flex items-center gap-0.5"><Star className="w-3 h-3 text-emerald-500" />{r.review}/5</span>}
        </div>
        {r.nights != null && (
          <p className="text-sm text-slate-600 font-medium mb-1">
            {r.nights} night{r.nights === 1 ? "" : "s"}{r.total != null ? ` \u00b7 $${r.total} total` : ""}
            {r.checkin ? ` \u00b7 ${r.checkin} \u2192 ${r.checkout}` : ""}
          </p>
        )}
        <TagList tags={r.amenities} max={5} />
      </>
    );
  } else if (tab === "Activities") {
    body = (
      <>
        <div className="flex items-start justify-between">
          <h4 className="font-bold text-slate-900 mb-1.5 flex items-center gap-1.5"><Ticket className="w-4 h-4 text-indigo-500" />{r.name}</h4>
          {r.price != null && <Price>${r.price}</Price>}
        </div>
        <p className="text-sm text-slate-500 mb-1">{r.city}{r.country ? `, ${r.country}` : ""}</p>
        <div className="flex gap-1.5 flex-wrap"><Tag>{r.difficulty}</Tag><Tag>{r.duration != null ? `${r.duration}h` : null}</Tag></div>
        <TagList tags={r.tags} />
      </>
    );
  } else {
    body = (
      <>
        <div className="flex items-start justify-between">
          <h4 className="font-bold text-slate-900 mb-1.5 flex items-center gap-1.5"><Car className="w-4 h-4 text-indigo-500" />{r.type} &mdash; {r.model}</h4>
          {r.pricePerDay != null && <Price>${r.pricePerDay}/day</Price>}
        </div>
        <p className="text-sm text-slate-500 mb-1">{r.company} &middot; {r.city}{r.country ? `, ${r.country}` : ""}</p>
        {r.total != null && <p className="text-sm text-slate-600 font-medium mb-1">{r.days} day{r.days === 1 ? "" : "s"} &middot; ${r.total} total</p>}
        <div className="flex gap-1.5 flex-wrap"><Tag>{r.seats != null ? `${r.seats} seats` : null}</Tag><Tag>{r.transmission}</Tag></div>
      </>
    );
  }
  const kind = tab === "Destinations" ? sceneFor(r.title, r.climate, r.tags)
    : tab === "Flights" ? "flight" : tab === "Hotels" ? "hotel" : tab === "Cars" ? "road"
    : sceneFor(r.name, r.tags, r.city);
  const seed = String(r.title ?? r.name ?? r.flightNumber ?? r.model ?? "");
  return (
    <div className="bg-white border border-slate-200 rounded-xl overflow-hidden hover:border-indigo-200 hover:shadow-md transition-all flex flex-col">
      <div className="flex-1 p-5 flex gap-4 items-start">
        <Scene kind={kind} seed={seed} className={`${tab === "Destinations" ? "w-32" : "w-24"} rounded-lg`} />
        <div className="flex-1 min-w-0">{body}</div>
      </div>
      {onAdd && (
        <button onClick={onAdd}
          className="mx-5 mb-5 py-2 text-sm font-semibold rounded-lg bg-indigo-50 text-indigo-700 border border-indigo-200 hover:bg-indigo-100 transition-colors flex items-center justify-center gap-1.5">
          <Plus className="w-3.5 h-3.5" /> Add to trip
        </button>
      )}
    </div>
  );
}

function tripItemLabel(i: TripItem): string {
  const d = i.data;
  if (i.type === "Flights") return `${d.airline} ${d.flightNumber}: ${d.origin} \u2192 ${d.destination}${d.departDate ? ` (${d.departDate})` : ""}`;
  if (i.type === "Hotels") return `${d.name}${d.nights ? ` \u00b7 ${d.nights} night${d.nights === 1 ? "" : "s"}` : ""}`;
  if (i.type === "Cars") return `${d.type} (${d.model}) \u00b7 ${d.company}${d.city ? ` in ${d.city}` : ""}`;
  return `${d.name}${d.city ? ` in ${d.city}` : ""}`;
}

function TripCart({ items, total, onRemove, onClear }:
  { items: TripItem[]; total: number; onRemove: (id: number) => void; onClear: () => void }) {
  const icon = (t: Component) => t === "Flights" ? <Plane className="w-3.5 h-3.5 text-indigo-500" />
    : t === "Hotels" ? <Hotel className="w-3.5 h-3.5 text-indigo-500" />
    : t === "Cars" ? <Car className="w-3.5 h-3.5 text-indigo-500" />
    : <Ticket className="w-3.5 h-3.5 text-indigo-500" />;
  const price = (i: TripItem) => i.type === "Hotels" ? Number(i.data.total ?? i.data.price ?? 0)
    : i.type === "Cars" ? Number(i.data.total ?? i.data.pricePerDay ?? 0)
    : Number(i.data.price ?? 0);
  return (
    <div className="bg-gradient-to-br from-indigo-50 to-purple-50 border border-indigo-200 rounded-xl p-4 mb-6">
      <div className="flex items-center justify-between mb-3">
        <h3 className="text-base font-bold text-slate-900 flex items-center gap-1.5"><Briefcase className="w-4 h-4 text-indigo-600" /> Your Trip</h3>
        {items.length > 0 && (
          <button onClick={onClear} className="text-sm text-slate-500 hover:text-red-500 transition-colors">Clear all</button>
        )}
      </div>
      {items.length === 0 ? (
        <p className="text-sm text-slate-500">No items yet &mdash; search for flights, hotels or activities and click <span className="font-semibold">Add to trip</span> to build your itinerary.</p>
      ) : (
        <>
          <ul className="space-y-2">
            {items.map(i => (
              <li key={i.id} className="flex items-center gap-2 bg-white rounded-lg border border-slate-200 px-3 py-2">
                {icon(i.type)}
                <span className="flex-1 text-sm text-slate-700 truncate">{tripItemLabel(i)}</span>
                <span className="text-sm font-semibold text-emerald-700">${price(i).toFixed(2)}</span>
                <button onClick={() => onRemove(i.id)} className="text-slate-400 hover:text-red-500 transition-colors" aria-label="Remove">
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </li>
            ))}
          </ul>
          <div className="flex items-center justify-between mt-3 pt-3 border-t border-indigo-200">
            <span className="text-sm text-slate-500">{items.length} item{items.length === 1 ? "" : "s"} &middot; flights, hotels &amp; activities</span>
            <span className="text-base font-extrabold text-slate-900">Total ${total.toFixed(2)}</span>
          </div>
        </>
      )}
    </div>
  );
}
