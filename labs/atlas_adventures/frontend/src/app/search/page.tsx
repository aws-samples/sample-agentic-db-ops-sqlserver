"use client";

// Hybrid Search: the Lab 2, Pattern 4 retrieval pipeline, one stage at a time.
// 1 Retrieve (fuzzy, full-text, vector in SQL Server; graph in Neptune), 2 Fuse (RRF), 3 Rerank (Cohere).
// Every value on the page comes from the run; nothing is scripted.

import { useState, useEffect, useCallback, type ReactNode } from "react";
import { Loader2, Search, ArrowUp, ArrowDown, Minus, ChevronDown, ChevronRight, X, Zap, Sparkles } from "lucide-react";
import Header from "../components/Header";
import Scene, { sceneFor } from "../components/Scene";
import { consoleHeaders, ensureConsoleSession } from "../components/consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

// Requests that test what the graph knows. "tests" says which connection the graph has to follow.
const EXAMPLES: { group: string; label: string; q: string; tests: string }[] = [
  { group: "Bob's trip", label: "Bob's request", q: "Family beach trip in Europe in July, flying direct from London. Thinking Barcelna, Lisbon or a Greek island. We'd love an oceanfront balcony, shallow water safe for our toddler, and a place within a 10-minute walk of the beach. Under $250 a night with 2+ bedrooms. Our dog comes too, so ideally near a dog-friendly beach cafe.",
    tests: "The challenge: can Kai look past a typo (Barcelna), understand a toddler's and a dog's needs, check July and confirm a direct flight from London, all from one casual sentence?" },
  { group: "Bob's trip", label: "Fuzzy edge case: Barcelna", q: "Beach holiday in Barcelna in July with a toddler",
    tests: "Fuzzy search fixes the typo: Barcelona comes first, with or without the graph" },
  { group: "Bob's trip", label: "Shallow water for a toddler", q: "Calm, shallow water for a toddler, somewhere in Europe in July",
    tests: "Meaning, not words: Mallorca's calm, shallow bay comes first, with or without the graph" },
  { group: "Bob's trip", label: "Greek island, direct from London", q: "Greek island beach trip in July, flying direct from London",
    tests: "Facts in another database: Crete and Santorini have direct London flights in July. The graph lifts both from about 0.2 to 0.8" },
  { group: "Seasons", label: "Penguins in December", q: "See penguins with the kids in December",
    tests: "Seasons by hemisphere: December is summer in Cape Town" },
  { group: "Seasons", label: "Warm beach in December", q: "Warm beach holiday with the kids in December, snorkeling every day",
    tests: "Seasons by hemisphere: the graph moves the top pick to the southern summer" },
  { group: "Seasons", label: "Snow and a kids club", q: "Snow and a kids club in February",
    tests: "Who a stay suits: a kids club makes a resort right for families; northern winter" },
  { group: "Connections", label: "Beach from London in January", q: "Beach holiday in January, flying from London",
    tests: "Facts in another database: which coast has direct London flights in January" },
  { group: "Connections", label: "Surf lessons, SUV", q: "Surf lessons for the kids in July, direct flights from London and an SUV for the boards",
    tests: "Surfing is a water activity; direct London flights in July; SUV rentals" },
  { group: "Connections", label: "Canoe on a mountain lake", q: "Paddle a canoe on a mountain lake in July",
    tests: "Kinds of things: canoeing is paddling, a water activity; mountains; July" },
  { group: "Connections", label: "Two kids, two interests", q: "Our 11-year-old loves ancient history and our 8-year-old only wants to be in the water. A family trip in July from London",
    tests: "Kinds of things: one place with both a culture and a water activity. Without the graph, Rome comes first" },
  { group: "Control", label: "Fuzzy edge case: Reykjavk", q: "Northern lights in Reykjavk",
    tests: "Control: fuzzy search fixes the typo and the graph adds nothing" },
];
const GROUPS = ["Bob's trip", "Seasons", "Connections", "Control"];

type Fact = { fact: string; source: string };
type Hit = { destination: string; record?: string | null; rank: number; score: number | string | null; facts?: Fact[] };
type Retriever = { hits: Hit[]; ms: number; state: "ok" | "error" | "not_built" | "unavailable"; error?: string; linked?: { kind: string; concept: string; label: string }[] };
type Fused = { destination: string; score: number; parts: Record<string, number> };
type Final = { destination: string; record: string; relevance: number; fused_rank: number; parts: Record<string, number>; card: string; facts: Fact[] };
type GNode = { id: string; label: string; kind: string; source?: string | null; matched: boolean };
type GEdge = { from: string; to: string; label: string; negative: boolean };
type Stage = { fused: Fused[]; final: Final[]; rerank_ms: number; rerank_error: string | null };
type Resp = {
  query: string; rrf_k: number; retrievers: Record<string, Retriever>; graph_ready: boolean;
  without_graph: Stage; with_graph: Stage | null; total_ms: number;
};

const RETRIEVERS: { key: string; name: string; where: string; finds: string; score: string; color: string }[] = [
  { key: "fuzzy", name: "Fuzzy", where: "usp_RetrieveFuzzy · JARO_WINKLER_SIMILARITY", finds: "the spelling detective: catches names even when misspelled, so Barcelna still finds Barcelona", score: "similarity", color: "amber" },
  { key: "fulltext", name: "Full-text", where: "usp_RetrieveFulltext · FREETEXTTABLE", finds: "the keyword scanner: finds the exact words in destination descriptions, such as beach, island and coast", score: "rank", color: "sky" },
  { key: "vector", name: "Vector", where: "usp_RetrieveVector · VECTOR_DISTANCE", finds: "the vibe reader: looks past the words to the meaning, such as a relaxed family trip by the sea", score: "cosine distance", color: "purple" },
  { key: "graph", name: "Graph", where: "Amazon Neptune · travel ontology (SPARQL)", finds: "the fact checker: connects real travel facts, such as the best months, who a place suits and direct flights", score: "graph score", color: "emerald" },
];
// line: the divider colour inside a retriever card, the same as its outline
const COLOR: Record<string, { text: string; bg: string; border: string; line: string }> = {
  sky: { text: "text-sky-700", bg: "bg-sky-50", border: "border-sky-300 border-t-sky-500", line: "border-sky-300" },
  amber: { text: "text-amber-700", bg: "bg-amber-50", border: "border-amber-300 border-t-amber-500", line: "border-amber-300" },
  purple: { text: "text-purple-700", bg: "bg-purple-50", border: "border-purple-300 border-t-purple-500", line: "border-purple-300" },
  emerald: { text: "text-emerald-700", bg: "bg-emerald-50", border: "border-emerald-300 border-t-emerald-500", line: "border-emerald-300" },
};
const SHORT: Record<string, string> = { fuzzy: "F", fulltext: "T", vector: "V", graph: "G" };

// The title already says "Act n", so no number badge.
function StageTitle({ title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <div className="flex items-baseline gap-3 mb-3 rounded-xl border border-indigo-200 bg-indigo-50/60 px-3 py-2">
      <h2 className="text-base font-bold text-indigo-950 whitespace-nowrap shrink-0">{title}</h2>
      <span className="text-sm text-indigo-950/80">{children}</span>
    </div>
  );
}

function RankBadge({ retriever, rank }: { retriever: string; rank?: number }) {
  const r = RETRIEVERS.find(x => x.key === retriever)!;
  const c = COLOR[r.color];
  if (!rank) return <span className="inline-block w-12 text-center text-xs text-slate-300">&mdash;</span>;
  return <span title={`${r.name} rank ${rank}`} className={`inline-block w-12 text-center text-xs font-semibold rounded ${c.bg} ${c.text}`}>#{rank}</span>;
}

function RetrieverCard({ meta, data }: { meta: typeof RETRIEVERS[number]; data?: Retriever }) {
  const c = COLOR[meta.color];
  return (
    <div className={`bg-white rounded-2xl border border-t-4 shadow-sm ${c.border} p-4 flex flex-col`}>
      <div className="flex items-center justify-between">
        <h3 className={`text-sm font-bold ${c.text}`}>{meta.name}</h3>
        {data && data.state === "ok" && <span className="text-[11px] font-semibold rounded-full bg-slate-100 text-slate-600 px-2 py-0.5 tabular-nums">{data.ms.toLocaleString("en-US")} ms</span>}
      </div>
      <code className="block text-[11px] text-indigo-700 mt-0.5 truncate" title={meta.where}>{meta.where}</code>
      <div className={`text-xs text-slate-600 mt-1 pb-2 border-b ${c.line}`}>Finds {meta.finds}</div>
      {meta.key === "graph" && data?.linked && data.linked.length > 0 && (
        <div className={`mt-2 pb-2 border-b ${c.line}`}>
          <div className="text-[11px] text-slate-500 mb-1">Concepts linked from the request</div>
          <div className="flex flex-wrap gap-1">
            {data.linked.map(l => (
              <span key={`${l.kind}-${l.concept}`} title={`${l.kind}: ${l.concept}`} className="text-[11px] bg-emerald-50 text-emerald-800 border border-emerald-200 rounded px-1.5">
                {l.concept} <span className="opacity-60">{l.kind}</span>
              </span>
            ))}
          </div>
        </div>
      )}
      <ol className="mt-1 text-sm flex-1">
        {!data && <li className="text-slate-400 text-xs">&hellip;</li>}
        {data?.state === "not_built" && <li className="text-xs text-slate-500">The graph isn&apos;t built yet. You build it in Lab 2, Pattern 4, step 1.3 Graph search.</li>}
        {(data?.state === "error" || data?.state === "unavailable") && <li className="text-xs text-red-600" title={data.error}>Not available: {data.error}</li>}
        {data?.state === "ok" && data.hits.length === 0 && (
          <li className="text-xs text-slate-500">{meta.key === "fuzzy" ? "No destination name in the request" : "No match"}</li>
        )}
        {data?.hits.map(h => (
          <li key={h.destination} className={`flex items-center gap-2 py-1.5 border-b last:border-0 ${c.line}`}>
            <span className="w-4 text-xs text-slate-400">{h.rank}</span>
            <span className="flex-1 text-slate-800">{h.destination}</span>
            <span className="text-xs text-slate-500" title={meta.score}>{h.score}</span>
          </li>
        ))}
      </ol>
      {data?.state === "ok" && data.hits.length > 0 && <div className="text-[11px] text-slate-400 mt-1 text-right">score: {meta.score}</div>}
    </div>
  );
}

// Node colours by kind; matched and root nodes use the theme variables in globals.css.
const KIND_COLOR: Record<string, { light: string; dark: string; caption: string }> = {
  season: { light: "#16a34a", dark: "#4ade80", caption: "season" },
  feature: { light: "#0284c7", dark: "#38bdf8", caption: "feature" },
  activity: { light: "#9333ea", dark: "#c084fc", caption: "activity" },
  stay: { light: "#ea580c", dark: "#fb923c", caption: "stay" },
  car: { light: "#64748b", dark: "#94a3b8", caption: "rental car" },
  route: { light: "#64748b", dark: "#94a3b8", caption: "flight route" },
  concept: { light: "#475569", dark: "#cbd5e1", caption: "concept" },
  traveler: { light: "#475569", dark: "#cbd5e1", caption: "traveler" },
  month: { light: "#475569", dark: "#cbd5e1", caption: "month" },
  city: { light: "#475569", dark: "#cbd5e1", caption: "home city" },
  destination: { light: "#312e81", dark: "#6366f1", caption: "destination" },
};

// Links from the destination are named by the node's own caption; "is a" is drawn without a label.
const LABELLED = new Set(["suits", "not for", "includes", "from"]);

type Layout = { nodes: GNode[]; edges: GEdge[]; pos: Map<string, { x: number; y: number; w: number }>; width: number; height: number };

// Columns by distance from the destination: what it has, then what those connect to.
function layout(g: { nodes: GNode[]; edges: GEdge[] }, onlyMatched: boolean, big: boolean): Layout {
  const root = g.nodes.find(n => n.kind === "destination")!;
  const nbrs = new Map<string, string[]>();
  g.edges.forEach(e => { nbrs.set(e.from, [...(nbrs.get(e.from) || []), e.to]); nbrs.set(e.to, [...(nbrs.get(e.to) || []), e.from]); });
  const depth = new Map<string, number>([[root.id, 0]]);
  const queue = [root.id];
  while (queue.length) { const id = queue.shift()!; for (const n of nbrs.get(id) || []) if (!depth.has(n)) { depth.set(n, depth.get(id)! + 1); queue.push(n); } }
  let nodes = g.nodes, edges = g.edges;
  if (onlyMatched) {  // keep each path from the destination to a concept the request linked
    const keep = new Set<string>([root.id]);
    g.nodes.filter(n => n.matched).forEach(n => {
      const walk = (id: string) => {
        if (keep.has(id) && id !== n.id) return;
        keep.add(id);
        (nbrs.get(id) || []).filter(m => (depth.get(m) ?? 99) < (depth.get(id) ?? 99)).forEach(walk);
      };
      walk(n.id);
    });
    nodes = g.nodes.filter(n => keep.has(n.id));
    edges = g.edges.filter(e => keep.has(e.from) && keep.has(e.to));
  }
  const order = ["season", "feature", "activity", "stay", "car", "route"];
  const cols: GNode[][] = [];
  nodes.forEach(n => { const d = depth.get(n.id) ?? 1; (cols[d] ||= []).push(n); });
  cols[1]?.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
  const ROW = big ? 46 : 40, W = big ? [190, 330, 220, 190] : [160, 280, 190, 170], GAP = big ? 110 : 80;
  const pos = new Map<string, { x: number; y: number; w: number }>();
  const rows = Math.max(...cols.map(c => c?.length || 0));
  const height = rows * ROW + 24;
  let x = 0;
  cols.forEach((col, d) => {
    if (!col) return;
    if (d > 1) {  // place each node near the average height of what it connects to
      const y = (n: GNode) => { const ys = (nbrs.get(n.id) || []).map(m => pos.get(m)?.y).filter((v): v is number => v != null); return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : 0; };
      col.sort((a, b) => y(a) - y(b));
    }
    const w = W[Math.min(d, W.length - 1)];
    const top = (height - col.length * ROW) / 2;
    col.forEach((n, i) => pos.set(n.id, { x, y: top + i * ROW + ROW / 2, w }));
    x += w + GAP;
  });
  return { nodes, edges, pos, width: x - GAP, height };
}

function GraphSvg({ g, onlyMatched, big }: { g: { nodes: GNode[]; edges: GEdge[] }; onlyMatched: boolean; big: boolean }) {
  const dark = typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  const L = layout(g, onlyMatched, big);
  const fs = big ? 13 : 12, ch = fs * 0.56;
  const clip = (s: string, w: number) => (s.length * ch > w - 18 ? s.slice(0, Math.floor((w - 18) / ch) - 1) + "\u2026" : s);
  const matched = new Set(L.nodes.filter(n => n.matched).map(n => n.id));
  return (
    <svg width={L.width} height={L.height} role="img" aria-label="Travel graph" style={{ fontSize: fs }}>
      {L.edges.map((e, i) => {
        const a = L.pos.get(e.from), b = L.pos.get(e.to);
        if (!a || !b) return null;
        const [l, r] = a.x <= b.x ? [a, b] : [b, a];
        const x1 = l.x + l.w, x2 = r.x, mx = (x1 + x2) / 2;
        const hit = matched.has(e.to) || matched.has(e.from);
        const color = e.negative ? "var(--g-neg)" : hit ? "var(--g-hit)" : "var(--g-edge)";
        return (
          <g key={i}>
            <path d={`M${x1},${l.y} C${mx},${l.y} ${mx},${r.y} ${x2},${r.y}`} fill="none" stroke={color}
              strokeWidth={hit || e.negative ? 2 : 1.2} strokeDasharray={e.negative ? "5 4" : undefined} />
            {LABELLED.has(e.label) && (
              <text x={mx} y={(l.y + r.y) / 2 - 4} textAnchor="middle" paintOrder="stroke" stroke="var(--g-bg)" strokeWidth={3} fill={e.negative ? "var(--g-neg)" : "var(--g-edge-label)"} fontSize={fs - 2}>{e.label}</text>
            )}
          </g>
        );
      })}
      {L.nodes.map(n => {
        const p = L.pos.get(n.id);
        if (!p) return null;
        const k = KIND_COLOR[n.kind] || KIND_COLOR.concept;
        const accent = dark ? k.dark : k.light;
        const root = n.kind === "destination";
        return (
          <g key={n.id}>
            <title>{`${k.caption}: ${n.label}${n.source ? ` [${n.source}]` : ""}${n.matched ? " - linked from your request" : ""}`}</title>
            <rect x={p.x} y={p.y - 14} width={p.w} height={28} rx={8}
              fill={root ? "var(--g-root)" : n.matched ? "var(--g-match)" : "var(--g-node)"}
              stroke={root ? "var(--g-root)" : n.matched ? "var(--g-match-line)" : "var(--g-node-line)"} strokeWidth={n.matched ? 2 : 1} />
            {!root && <rect x={p.x} y={p.y - 14} width={4} height={28} rx={2} fill={accent} />}
            <text x={p.x + 12} y={p.y + 4} fill={root ? "var(--g-root-text)" : n.matched ? "var(--g-match-text)" : "var(--g-node-text)"}
              fontWeight={root || n.matched ? 600 : 400}>{clip(n.label, p.w - (root ? 0 : k.caption.length * (fs - 3) * 0.56 + 8))}</text>
            {!root && <text x={p.x + p.w - 8} y={p.y + 4} textAnchor="end" fontSize={fs - 3} fill="var(--g-edge-label)">{k.caption}</text>}
          </g>
        );
      })}
    </svg>
  );
}

function GraphPicture({ destination, query }: { destination: string; query: string }) {
  const [g, setG] = useState<{ nodes: GNode[]; edges: GEdge[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [onlyMatched, setOnlyMatched] = useState(false);
  const [big, setBig] = useState(false);
  useEffect(() => {
    let live = true;
    fetch(`${API_BASE}/api/graph-neighborhood?destination=${encodeURIComponent(destination)}&q=${encodeURIComponent(query)}`,
      { headers: consoleHeaders(), credentials: "same-origin" })
      .then(r => r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))
      .then(d => { if (live) setG(d); })
      .catch(e => { if (live) setErr(e.message); });
    return () => { live = false; };
  }, [destination, query]);
  useEffect(() => {
    if (!big) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setBig(false); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [big]);
  if (err) return <div className="text-xs text-red-600">Graph not available: {err}</div>;
  if (!g) return <div className="text-xs text-slate-400 flex items-center gap-2"><Loader2 className="w-3 h-3 animate-spin" /> Reading the graph&hellip;</div>;
  if (!g.nodes.length) return <div className="text-xs text-slate-500">No graph facts for {destination}.</div>;
  const nMatched = g.nodes.filter(n => n.matched).length;
  const controls = (
    <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
      <label className="flex items-center gap-1.5 cursor-pointer select-none">
        <input type="checkbox" role="switch" checked={onlyMatched} onChange={e => setOnlyMatched(e.target.checked)} className="accent-emerald-600" />
        Only what matched your request ({nMatched})
      </label>
      <span className="flex items-center gap-1"><i className="inline-block w-3 h-3 rounded border-2 border-emerald-500 bg-emerald-50" /> linked from your request</span>
      <span className="flex items-center gap-1"><i className="inline-block w-4 border-t-2 border-dashed border-red-500" /> not suitable</span>
      <span className="text-slate-400">{g.nodes.length} nodes &middot; {g.edges.length} links &middot; hover a node for its record</span>
      {!big && <button onClick={() => setBig(true)} className="ml-auto text-indigo-600 hover:text-indigo-800 font-medium">Expand &#x2197;</button>}
    </div>
  );
  return (
    <div className="space-y-2">
      {controls}
      <div className="overflow-x-auto rounded-lg border border-slate-300 bg-slate-50 p-3">
        <GraphSvg g={g} onlyMatched={onlyMatched} big={false} />
      </div>
      {big && (
        <div className="fixed inset-0 z-[100] bg-black/60 flex items-center justify-center p-6" onClick={() => setBig(false)}>
          <div className="bg-white rounded-xl border border-slate-200 shadow-2xl max-w-[96vw] max-h-[92vh] overflow-auto p-5 space-y-3" onClick={e => e.stopPropagation()} role="dialog" aria-label={`${destination} in the travel graph`}>
            <div className="flex items-center justify-between">
              <h3 className="text-lg font-bold text-slate-900">{destination} in the travel graph</h3>
              <button onClick={() => setBig(false)} className="text-slate-500 hover:text-slate-900 text-2xl leading-none" aria-label="Close">&times;</button>
            </div>
            {controls}
            <div className="overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-4">
              <GraphSvg g={g} onlyMatched={onlyMatched} big />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Move({ from, to }: { from: number; to: number }) {
  if (from === to) return <span className="inline-flex items-center text-xs text-slate-400"><Minus className="w-3 h-3" /></span>;
  return from > to
    ? <span className="inline-flex items-center text-xs text-emerald-700" title={`fusion rank ${from} → ${to}`}><ArrowUp className="w-3 h-3" />{from - to}</span>
    : <span className="inline-flex items-center text-xs text-red-600" title={`fusion rank ${from} → ${to}`}><ArrowDown className="w-3 h-3" />{to - from}</span>;
}

// The search outlives the page: leaving for another page (SRE, chat) unmounts this component,
// so the request in flight and the last result are kept here and in sessionStorage, and picked up on return.
const LAST_KEY = "atlas-hybrid-last";
let inflight: { q: string; p: Promise<Resp> } | null = null;
function loadLast(): { q: string; data: Resp } | null {
  try { return JSON.parse(sessionStorage.getItem(LAST_KEY) || "null"); } catch { return null; }
}
function searchOnce(q: string): Promise<Resp> {
  if (inflight && inflight.q === q) return inflight.p;
  const p = (async () => {
    await ensureConsoleSession(API_BASE);
    const res = await fetch(`${API_BASE}/api/hybrid-search?q=${encodeURIComponent(q)}`, { headers: consoleHeaders(), credentials: "same-origin" });
    if (res.status === 401) throw new Error("Open the Atlas site from AtlasAdventuresURL in Event outputs to use this page.");
    if (!res.ok) throw new Error(`Search failed (HTTP ${res.status})`);
    const d: Resp = await res.json();
    try { sessionStorage.setItem(LAST_KEY, JSON.stringify({ q, data: d })); } catch { /* storage full or private mode */ }
    return d;
  })();
  const entry = { q, p };
  inflight = entry;
  p.finally(() => { if (inflight === entry) inflight = null; }).catch(() => {});
  return p;
}

export default function HybridSearchPage() {
  const [query, setQuery] = useState(EXAMPLES[0].q);
  const [data, setData] = useState<Resp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [useGraph, setUseGraph] = useState(true);
  const [moreOpen, setMoreOpen] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  // Saved queries: the examples (always the current ones) plus your own searches, kept in this browser.
  // x hides an example or deletes one of yours; Reset brings the hidden examples back.
  type Saved = { label: string; q: string; tests?: string; group?: string };
  const SAVED_KEY = "atlas-saved-searches";
  const [mine, setMine] = useState<Saved[]>([]);
  const [hidden, setHidden] = useState<string[]>([]);
  useEffect(() => {
    try {
      const s = JSON.parse(localStorage.getItem(SAVED_KEY) || "null");
      if (s && Array.isArray(s.mine)) { setMine(s.mine); setHidden(Array.isArray(s.hidden) ? s.hidden : []); return; }
      // The older list held examples and your searches together: keep only your searches
      const old = JSON.parse(localStorage.getItem("atlas-saved-queries") || "null");
      if (Array.isArray(old)) {
        const isExample = (q: string) => EXAMPLES.some(e => e.q === q) || /^Beach trip in (Santorni|Europe)/.test(q);
        setMine(old.filter((x: Saved) => x?.q && !isExample(x.q) && !/eco-friendly/i.test(x.q)).map((x: Saved) => ({ label: x.label, q: x.q })));
      }
    } catch { /* none saved */ }
  }, []);
  const store = (m: Saved[], h: string[]) => {
    setMine(m); setHidden(h);
    try { localStorage.setItem(SAVED_KEY, JSON.stringify({ mine: m, hidden: h })); } catch { /* private mode */ }
  };
  const examples = EXAMPLES.filter(e => !hidden.includes(e.q));
  const saved: Saved[] = [...examples, ...mine];
  const remember = (q: string) => {
    const t = q.trim();
    if (!t || saved.some(x => x.q === t)) return;
    store([...mine, { label: t.length > 40 ? t.slice(0, 38) + "\u2026" : t, q: t }], hidden);
  };
  const selected = saved.find(x => x.q === query.trim());

  const wait = useCallback(async (p: Promise<Resp>, alive: () => boolean = () => true) => {
    setLoading(true);
    setError(null);
    try {
      const d = await p;
      if (alive()) setData(d);
    } catch (e) {
      if (alive()) setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  const run = useCallback(async (q: string) => {
    if (!q.trim()) return;
    setOpen(null);
    await wait(searchOnce(q.trim()));
  }, [wait]);

  // Coming back to the page: show the last result, and keep waiting for a search still running.
  useEffect(() => {
    let alive = true;
    queueMicrotask(() => {
      if (!alive) return;
      const last = loadLast();
      const running = inflight;
      if (running) {
        setQuery(running.q);
        if (last && last.q === running.q) setData(last.data);
        wait(running.p, () => alive);
      } else if (last) {
        setQuery(last.q);
        setData(last.data);
      }
    });
    return () => { alive = false; };
  }, [wait]);


  const graphOn = useGraph && (data ? data.graph_ready : true);
  const stage = data ? (graphOn ? data.with_graph! : data.without_graph) : null;
  const used = graphOn ? ["fuzzy", "fulltext", "vector", "graph"] : ["fuzzy", "fulltext", "vector"];
  const k = data?.rrf_k ?? 60;
  const other = data && data.graph_ready ? (graphOn ? data.without_graph : data.with_graph) : null;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header />
      <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
        <div className="flex items-center gap-3 bg-gradient-to-r from-indigo-50 to-white border border-slate-200 rounded-2xl px-5 py-4 shadow-sm">
          <div className="rounded-xl p-2.5 bg-gradient-to-br from-indigo-500 to-purple-600 shrink-0"><Zap className="w-5 h-5 text-white" aria-hidden="true" /></div>
          <div className="flex-1 min-w-0">
            <h1 className="text-xl font-extrabold text-slate-900 tracking-tight">How Kai Finds the Right Trip</h1>
            <p className="text-sm text-slate-500">Kai&apos;s <code className="text-xs bg-white border border-slate-200 px-1 rounded text-indigo-700">search_destinations</code> tool, one stage at a time. Every value comes from the run.</p>
          </div>
        </div>
        <div className="grid gap-4 md:grid-cols-2 items-stretch">
          <div className="rounded-2xl border border-indigo-200 bg-indigo-50/60 p-4 shadow-sm text-sm text-indigo-950">
            <p>Real travel requests are messy: typos, rough ideas, family needs and flight rules in one sentence. No single search handles all of that, so Kai works in three acts:</p>
            <ol className="mt-2 space-y-1.5">
              {[
                ["Investigate", "four specialist searches read the request from different angles: three in SQL Server 2025, one in Amazon Neptune."],
                ["Weigh the clues", "a formula (RRF) combines their results."],
                ["Judge", "a reranker (Cohere Rerank 3.5) reads the evidence and picks the best match."],
              ].map(([t, d], i) => (
                <li key={t} className="flex gap-2">
                  <span className="w-5 h-5 shrink-0 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 text-white text-[11px] font-bold flex items-center justify-center">{i + 1}</span>
                  <span><b>{t}:</b> {d}</span>
                </li>
              ))}
            </ol>
          </div>
          <div className="flex gap-4 rounded-2xl border border-indigo-200 bg-indigo-50/60 p-4 text-sm text-indigo-950 shadow-sm">
            <Scene kind="beach" seed="bob" className="hidden sm:block w-28 rounded-xl self-start" />
            <div>
              <b>Follow Bob&apos;s story:</b> a July beach trip from London with a toddler and a dog, and one misspelled guess (&quot;Barcelna&quot;).
              Run <b>Bob&apos;s request</b>, then switch <b>Include the graph</b> off and on.
              <ul className="mt-2 space-y-1">
                <li className="flex gap-2"><span className="mt-1 w-2 h-2 rounded-full bg-slate-400 shrink-0" /><span><b>Without the graph:</b> Barcelona comes first (about 0.31). Text search follows the name Bob typed and the beach words.</span></li>
                <li className="flex gap-2"><span className="mt-1 w-2 h-2 rounded-full bg-emerald-500 shrink-0" /><span><b>With the graph:</b> Crete (about 0.70) and Mallorca (about 0.59) move to the front: right for July, suits families, direct from London.</span></li>
              </ul>
            </div>
          </div>
        </div>

        {/* Request */}
        <div className="rounded-2xl border border-indigo-200 bg-indigo-50/60 shadow-sm p-3">
          <form onSubmit={e => { e.preventDefault(); remember(query); run(query); }} className="flex gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input value={query} onChange={e => setQuery(e.target.value)} maxLength={500}
                className="w-full pl-9 pr-3 py-2 text-sm bg-white border border-indigo-200 rounded-xl focus:outline-none focus:border-indigo-400" placeholder="Describe a trip" />
            </div>
            <button disabled={loading || !query.trim()} className="px-5 py-2 text-sm bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-600 hover:to-purple-700 text-white rounded-xl font-semibold shadow-sm disabled:opacity-50 inline-flex items-center gap-2">
              {loading && <Loader2 className="w-4 h-4 animate-spin" />} Search
            </button>
          </form>
          {/* Compact like the Destinations search: Bob's trip as small chips, the other groups in "More to try" */}
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            {[{ g: GROUPS[0], list: examples.filter(e => e.group === GROUPS[0]) as Saved[] }, { g: "Your searches", list: mine }]
              .filter(r => r.list.length).map(r => (
              <span key={r.g} className="contents">
                <span className="text-xs font-semibold text-indigo-800 mr-0.5">{r.g}:</span>
                {r.list.map(e => {
                  const on = query.trim() === e.q;
                  const own = !e.group;
                  return (
                    <span key={e.q} title={e.tests ? `${e.q}\n\nTests: ${e.tests}` : e.q}
                      className={`group inline-flex items-center rounded-full border text-xs transition-colors ${on ? "bg-gradient-to-r from-indigo-500 to-purple-600 border-transparent text-white shadow-sm" : own ? "bg-white border-slate-300 text-slate-700 hover:bg-slate-50" : "bg-white border-indigo-200 text-indigo-700 hover:bg-indigo-100"}`}>
                      <button type="button" disabled={loading} onClick={() => setQuery(e.q)} title="Fill the search box; then select Search" className="pl-2.5 pr-0.5 py-0.5">{e.label}</button>
                      <button type="button" aria-label={own ? `Delete ${e.label}` : `Hide ${e.label}`} title={own ? "Delete" : "Hide this example"}
                        onClick={() => own ? store(mine.filter(x => x.q !== e.q), hidden) : store(mine, [...hidden, e.q])}
                        className={`mr-1 rounded-full p-0.5 opacity-40 group-hover:opacity-100 ${on ? "hover:bg-white/20" : "hover:bg-indigo-200"}`}><X className="w-3 h-3" /></button>
                    </span>
                  );
                })}
              </span>
            ))}
            <span className="relative">
              <button type="button" disabled={loading} onClick={() => setMoreOpen(!moreOpen)} aria-expanded={moreOpen}
                className="inline-flex items-center gap-1 text-xs font-semibold text-white rounded-full px-3 py-0.5 bg-gradient-to-r from-indigo-500 via-purple-500 to-pink-500 shadow-sm hover:shadow-md hover:brightness-110 transition-all disabled:opacity-50">
                <Sparkles className="w-3 h-3" aria-hidden="true" />More to try {moreOpen ? "\u25b4" : "\u25be"}
              </button>
              {moreOpen && (
                <div role="listbox" className="absolute left-0 top-full mt-1 z-30 w-72 bg-white border border-slate-200 rounded-lg shadow-lg py-1 text-xs">
                  {GROUPS.slice(1).map(g => examples.filter(e => e.group === g)).filter(l => l.length).map(list => (
                    <div key={list[0].group} role="group" aria-label={list[0].group}>
                      <div className="flex items-center gap-1.5 px-2.5 py-1 font-bold text-indigo-800 bg-indigo-50">
                        <span className="w-1.5 h-1.5 rounded-full bg-indigo-400" aria-hidden="true" />{list[0].group}
                      </div>
                      {list.map(e => (
                        <button key={e.q} type="button" role="option" aria-selected={query.trim() === e.q} title={e.tests ? `Tests: ${e.tests}` : e.q}
                          onClick={() => { setMoreOpen(false); setQuery(e.q); }}
                          className={`block w-full text-left pl-5 pr-2.5 py-1 border-l-2 ml-2.5 border-indigo-200 hover:bg-indigo-50 ${query.trim() === e.q ? "text-indigo-800 font-semibold" : "text-slate-700"}`}>{e.label}</button>
                      ))}
                    </div>
                  ))}
                </div>
              )}
            </span>
            {hidden.length > 0 && (
              <button type="button" onClick={() => store(mine, [])} className="text-xs text-slate-500 hover:text-indigo-700 underline">
                Show {hidden.length} hidden example{hidden.length > 1 ? "s" : ""}
              </button>
            )}
          </div>
          {selected?.tests && <div className="mt-2 rounded-lg bg-white border border-indigo-200 px-3 py-1.5 text-xs text-slate-700"><span className="font-semibold text-indigo-800">What it tests:</span> {selected.tests}</div>}
          <div className="flex items-center gap-3 mt-2 pt-2 border-t border-indigo-200">
            {data && <span className="inline-flex items-center gap-1 text-xs rounded-full bg-white border border-indigo-200 text-slate-700 px-2.5 py-1 tabular-nums">Whole run {data.total_ms.toLocaleString("en-US")} ms</span>}
            <label className={`ml-auto flex items-center gap-2 text-xs font-semibold rounded-full border px-3 py-1 ${data && !data.graph_ready ? "text-slate-400 border-slate-200" : graphOn ? "text-white border-emerald-700 bg-emerald-600 shadow-sm" : "text-slate-800 border-slate-400 bg-white"}`}
              title={data && !data.graph_ready ? "Build the graph in Lab 2, Pattern 4, step 1.3 Graph search" : "Compare the pipeline with and without the graph retriever"}>
              <input type="checkbox" role="switch" checked={graphOn} disabled={!!data && !data.graph_ready} onChange={e => setUseGraph(e.target.checked)} className="accent-emerald-800" />
              Include the graph
            </label>
          </div>
          {error && <div className="text-sm text-red-600 mt-2">{error}</div>}
        </div>

        {data && stage && (
          <nav aria-label="Pipeline" className="grid grid-cols-1 md:grid-cols-3 gap-2 text-sm">
            {[
              { n: 1, href: "#retrieve", title: "Retrieve", line: `${used.length} retrievers · ${Math.max(...used.map(u => data.retrievers[u]?.ms ?? 0)).toLocaleString("en-US")} ms slowest`,
                sub: used.map(u => `${u} ${data.retrievers[u]?.hits.length ?? 0}`).join(" · ") },
              { n: 2, href: "#fuse", title: "Fuse with RRF", line: `${stage.fused.length} candidates · k = ${k}`, sub: stage.fused[0] ? `fused first: ${stage.fused[0].destination}` : "no candidates" },
              { n: 3, href: "#rerank", title: "Rerank", line: `Cohere Rerank 3.5 · ${stage.rerank_ms.toLocaleString("en-US")} ms`,
                sub: stage.final[0] ? `top pick: ${stage.final[0].destination} (${stage.final[0].relevance.toFixed(2)})` : (stage.rerank_error ?? "no result") },
            ].map((c, i) => (
              <a key={c.n} href={c.href} className="relative bg-white rounded-2xl border border-slate-200 px-4 py-3 shadow-sm hover:border-indigo-300 hover:shadow-md transition-all">
                <div className="flex items-center gap-2 font-semibold text-slate-900">
                  <span className="w-5 h-5 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 text-white text-[11px] flex items-center justify-center">{c.n}</span>{c.title}
                  {i < 2 && <span className="hidden md:block absolute -right-2 top-1/2 -translate-y-1/2 text-slate-300 z-10" aria-hidden="true">&#9654;</span>}
                </div>
                <div className="text-xs text-slate-600 mt-1">{c.line}</div>
                <div className="text-xs text-slate-400 truncate">{c.sub}</div>
              </a>
            ))}
          </nav>
        )}

        {!data && !loading && (
          <div className="flex items-center justify-center gap-2 bg-white rounded-2xl border border-dashed border-indigo-200 p-6 text-center text-slate-600">
            <Sparkles className="w-4 h-4 text-indigo-400 shrink-0" aria-hidden="true" />Pick a request above, or type your own and press <b>Search</b>. Each search calls Amazon Bedrock and Neptune, so it runs only when you ask.
          </div>
        )}
        {!data && loading && (
          <div className="flex items-center gap-2 text-slate-600"><Loader2 className="w-4 h-4 animate-spin" /> Running the four retrievers, fusion and rerank&hellip;</div>
        )}
        {data && <div className={loading ? "opacity-50 transition-opacity" : ""}>
          {/* 1 Retrieve */}
          <section id="retrieve" className="mb-6 scroll-mt-4">
            <StageTitle n={1} title="Act 1: Four specialists investigate">Each search reads the request through a different lens, all at the same time. Each one misses something another catches.</StageTitle>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
              {RETRIEVERS.map(r => <RetrieverCard key={r.key} meta={r} data={data?.retrievers[r.key]} />)}
            </div>
          </section>

          {/* 2 Fuse */}
          <section id="fuse" className="mb-6 scroll-mt-4">
            <StageTitle n={2} title={`Act 2: Weighing the clues (RRF, k = ${k})`}>
              score = &Sigma; 1 / ({k} + rank) over the lists that returned it{graphOn ? "" : " (graph left out)"}. No single loud signal wins: a destination that
              several specialists find scores higher than one that tops just one list. Hover an RRF score to see how it adds up.
            </StageTitle>
            <div className="bg-white rounded-2xl border border-indigo-200 shadow-sm overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs uppercase tracking-wide text-indigo-900 bg-indigo-50 border-b-2 border-indigo-500">
                  <tr>
                    <th className="text-left font-medium px-3 py-2 w-10">#</th>
                    <th className="text-left font-medium px-3 py-2">Destination</th>
                    {used.map(u => <th key={u} className="font-medium px-2 py-2 text-center">{RETRIEVERS.find(r => r.key === u)!.name}</th>)}
                    <th className="text-right font-medium px-3 py-2">RRF score</th>
                  </tr>
                </thead>
                <tbody>
                  {stage?.fused.map((f, i) => (
                    <tr key={f.destination} className="border-b border-indigo-200 last:border-0 hover:bg-indigo-50/50">
                      <td className="px-3 py-1.5 text-slate-400">{i + 1}</td>
                      <td className="px-3 py-1.5 font-medium"><span className="flex items-center gap-2"><Scene kind={sceneFor(f.destination)} seed={f.destination} className="w-10 rounded" />{f.destination}</span></td>
                      {used.map(u => <td key={u} className="px-2 py-1.5 text-center"><RankBadge retriever={u} rank={f.parts[u]} /></td>)}
                      <td className="px-3 py-1.5 text-right"
                        title={Object.values(f.parts).map(r => `1/(${k}+${r})`).join(" + ")}><span className="font-mono text-xs font-semibold rounded-md bg-indigo-50 text-indigo-800 px-2 py-0.5">{f.score.toFixed(4)}</span></td>
                    </tr>
                  ))}
                  {stage && stage.fused.length === 0 && <tr><td colSpan={used.length + 3} className="px-3 py-3 text-slate-500">No retriever returned a destination.</td></tr>}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-slate-500 mt-2">A destination found by several retrievers rises, even if none ranked it first. Hover a score to see its terms.</p>
          </section>

          {/* 3 Rerank */}
          <section id="rerank" className="scroll-mt-4">
            <StageTitle n={3} title="Act 3: The final verdict (Cohere Rerank 3.5)">
              The reranker reads the full request beside each of the top 20 candidates&apos; cards{graphOn ? " (description + graph facts)" : " (description)"} and picks the winner. It only judges; it can&apos;t add a destination.
              {stage && <span className="text-slate-400"> {stage.rerank_ms.toLocaleString("en-US")} ms</span>}
            </StageTitle>
            {stage?.rerank_error && <div className="text-sm text-red-600 mb-2">Rerank failed: {stage.rerank_error}</div>}
            <div className="space-y-2">
              {stage?.final.map((f, i) => {
                const key = `${graphOn}-${f.destination}`;
                const isOpen = open === key || (open === null && i === 0);  // the top pick starts open
                return (
                  <div key={key} className={`bg-white rounded-2xl border shadow-sm transition-all ${isOpen ? "border-indigo-300 ring-1 ring-indigo-100" : "border-slate-200 hover:border-indigo-200"}`}>
                    <button onClick={() => setOpen(isOpen ? "none" : key)} className="w-full flex items-center gap-3 px-3 py-2.5 text-left">
                      {isOpen ? <ChevronDown className="w-4 h-4 text-slate-400" /> : <ChevronRight className="w-4 h-4 text-slate-400" />}
                      <span className="w-5 text-slate-400 text-sm">{i + 1}</span>
                      <Scene kind={sceneFor(f.destination)} seed={f.destination} className="w-14 rounded-md" />
                      <span className="font-semibold w-32 flex items-center gap-1.5">{f.destination}{i === 0 && <span className="text-[10px] font-semibold uppercase tracking-wide bg-emerald-100 text-emerald-800 px-1.5 py-0.5 rounded-full">Top</span>}</span>
                      <span className="flex-1 flex items-center gap-2">
                        <span className="h-2 rounded-full bg-gradient-to-r from-indigo-500 to-purple-500" style={{ width: `${Math.max(4, f.relevance * 100) * 2}px` }} />
                        <span className="text-xs font-mono text-slate-600">{f.relevance.toFixed(3)}</span>
                      </span>
                      <span className="text-xs text-slate-500 w-32 text-right">fusion rank {f.fused_rank} <Move from={f.fused_rank} to={i + 1} /></span>
                      <span className="hidden md:flex gap-1">{Object.keys(f.parts).map(p => (
                        <span key={p} title={RETRIEVERS.find(r => r.key === p)!.name} className={`text-[10px] font-bold w-4 h-4 rounded flex items-center justify-center ${COLOR[RETRIEVERS.find(r => r.key === p)!.color].bg} ${COLOR[RETRIEVERS.find(r => r.key === p)!.color].text}`}>{SHORT[p]}</span>
                      ))}</span>
                    </button>
                    {isOpen && (
                      <div className="px-11 pb-3 text-sm space-y-2">
                        <div className="text-xs text-slate-500">What the reranker read for {f.destination} [{f.record}]</div>
                        <p className="text-slate-700 bg-slate-50 border border-slate-200 rounded-xl p-3 text-xs leading-relaxed">{f.card}</p>
                        {graphOn && (
                          <div className="pt-1">
                            <div className="text-xs text-slate-500 mb-1">The evidence file for {f.destination}: facts from the travel graph that the reranker read</div>
                            <GraphPicture destination={f.destination} query={data!.query} />
                          </div>
                        )}
                        {f.facts.length > 0 && (
                          <ul className="text-xs space-y-0.5">
                            {f.facts.map(x => (
                              <li key={x.fact + x.source} className="flex gap-2"><span className="text-emerald-700">&bull;</span><span className="flex-1">{x.fact}</span><span className="text-slate-400 font-mono">{x.source}</span></li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
            {stage && other && stage.final[0] && other.final[0] && (
              <div className="mt-3 text-sm bg-emerald-50 border border-emerald-200 rounded-2xl px-4 py-3 text-emerald-900 shadow-sm">
                {graphOn ? "With" : "Without"} the graph, the top pick is <b>{stage.final[0].destination}</b> at relevance {stage.final[0].relevance.toFixed(3)}.{" "}
                {graphOn ? "Without" : "With"} it: <b>{other.final[0].destination}</b> at {other.final[0].relevance.toFixed(3)}.
                <div className="mt-1"><b>The takeaway:</b> text search alone follows keywords and names. The graph brings in real-world facts, which shows why a destination actually fits.</div>
              </div>
            )}
          </section>
        </div>}
      </div>
    </div>
  );
}
