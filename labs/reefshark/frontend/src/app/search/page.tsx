"use client";

// Hybrid Search: the Lab 3 retrieval pipeline, one stage at a time.
// 1 Retrieve (fuzzy, full-text, vector in SQL Server; graph in Neptune), 2 Fuse (RRF), 3 Rerank (Cohere).
// Every value on the page comes from the run; nothing is scripted.

import { useState, useEffect, useCallback, type ReactNode } from "react";
import { Loader2, Search, ArrowUp, ArrowDown, Minus, ChevronDown, ChevronRight, X } from "lucide-react";
import Header from "../components/Header";
import { consoleHeaders, ensureConsoleSession } from "../components/consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

// Requests that test what the graph knows. "tests" says which connection the graph has to follow.
const EXAMPLES = [
  { label: "Bob's request", q: "Eco-friendly beach trip in Santorni for my family in July, flying from London. Kids love being in the water, and we need a rental car for our gear.",
    tests: "Bob's needs: water for the kids, July, a family stay (not adults-only), a direct London flight, an SUV" },
  { label: "Surf lessons", q: "Surf lessons for the kids in July, direct flights from London and an SUV for the boards",
    tests: "Surfing is a water activity; direct London flights in July; SUV rentals" },
  { label: "Penguins in December", q: "See penguins with the kids in December",
    tests: "Seasons by hemisphere: December is summer in Cape Town" },
  { label: "Warm beach in December", q: "Warm beach holiday with the kids in December, snorkeling every day",
    tests: "Seasons by hemisphere: the graph moves the top pick to the southern summer" },
  { label: "Snow + kids club", q: "Snow and a kids club in February",
    tests: "Who a stay suits: a kids club makes a resort right for families; northern winter" },
  { label: "Beach from London in January", q: "Beach holiday in January, flying from London",
    tests: "Facts in another database: which coast has direct London flights in January" },
  { label: "Canoe on a mountain lake", q: "Paddle a canoe on a mountain lake in July",
    tests: "Kinds of things: canoeing is paddling, a water activity; mountains; July" },
  { label: "Two kids, two interests", q: "Our 11-year-old loves ancient history and our 8-year-old only wants to be in the water. A family trip in July from London",
    tests: "Kinds of things: one place with both a culture and a water activity. Without the graph, Rome comes first" },
  { label: "Control: Reykjavk", q: "Northern lights in Reykjavk",
    tests: "Control: fuzzy search fixes the typo and the graph adds nothing" },
];

type Fact = { fact: string; source: string };
type Hit = { destination: string; record?: string | null; rank: number; score: number | string | null; facts?: Fact[] };
type Retriever = { hits: Hit[]; ms: number; state: "ok" | "error" | "not_built" | "unavailable"; error?: string; linked?: { kind: string; concept: string; label: string }[] };
type Fused = { destination: string; score: number; parts: Record<string, number> };
type Final = { destination: string; record: string; relevance: number; fused_rank: number; parts: Record<string, number>; card: string; facts: Fact[] };
type GNode = { id: string; label: string; kind: string; source?: string | null; matched: boolean };
type GEdge = { from: string; to: string; label: string; negative: boolean };
type EvalRow = { setting: string; hit_at_1: number; mrr: number; per_query: { top: string | null; hit: boolean }[] };
type EvalResult = { queries: { query: string; relevant: string[]; why: string }[]; settings: EvalRow[]; graph_ready: boolean };
type Stage = { fused: Fused[]; final: Final[]; rerank_ms: number; rerank_error: string | null };
type Resp = {
  query: string; rrf_k: number; retrievers: Record<string, Retriever>; graph_ready: boolean;
  without_graph: Stage; with_graph: Stage | null; total_ms: number;
};

const RETRIEVERS: { key: string; name: string; where: string; finds: string; score: string; color: string }[] = [
  { key: "fuzzy", name: "Fuzzy", where: "usp_RetrieveFuzzy · JARO_WINKLER_SIMILARITY", finds: "destination names, even mistyped", score: "similarity", color: "sky" },
  { key: "fulltext", name: "Full-text", where: "usp_RetrieveFulltext · FREETEXTTABLE", finds: "the words in the description", score: "rank", color: "amber" },
  { key: "vector", name: "Vector", where: "usp_RetrieveVector · VECTOR_DISTANCE", finds: "the meaning of the request", score: "cosine distance", color: "purple" },
  { key: "graph", name: "Graph", where: "Neptune · travel ontology (SPARQL)", finds: "facts: season, suitability, cars, flights", score: "graph score", color: "emerald" },
];
// line: the divider colour inside a retriever card, the same as its outline
const COLOR: Record<string, { text: string; bg: string; border: string; line: string }> = {
  sky: { text: "text-sky-700", bg: "bg-sky-50", border: "border-sky-300 border-t-sky-500", line: "border-sky-300" },
  amber: { text: "text-amber-700", bg: "bg-amber-50", border: "border-amber-300 border-t-amber-500", line: "border-amber-300" },
  purple: { text: "text-purple-700", bg: "bg-purple-50", border: "border-purple-300 border-t-purple-500", line: "border-purple-300" },
  emerald: { text: "text-emerald-700", bg: "bg-emerald-50", border: "border-emerald-300 border-t-emerald-500", line: "border-emerald-300" },
};
const SHORT: Record<string, string> = { fuzzy: "F", fulltext: "T", vector: "V", graph: "G" };

function StageTitle({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <div className="flex items-baseline gap-3 mb-3">
      <span className="w-6 h-6 shrink-0 rounded-full bg-slate-900 text-white text-xs font-bold flex items-center justify-center">{n}</span>
      <h2 className="text-base font-bold text-slate-900">{title}</h2>
      <span className="text-sm text-slate-500">{children}</span>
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
    <div className={`bg-white rounded-lg border border-t-4 shadow-sm ${c.border} p-3 flex flex-col`}>
      <div className="flex items-center justify-between">
        <h3 className={`text-sm font-bold ${c.text}`}>{meta.name}</h3>
        {data && data.state === "ok" && <span className="text-xs text-slate-400">{data.ms.toLocaleString("en-US")} ms</span>}
      </div>
      <div className="text-[11px] text-slate-500 font-mono mt-0.5">{meta.where}</div>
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
        {data?.state === "not_built" && <li className="text-xs text-slate-500">The graph isn&apos;t built yet. You build it in Lab 3, section 4 Graphs.</li>}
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

function Evaluation() {
  const [ev, setEv] = useState<{ state: string; result: EvalResult | null; error: string | null } | null>(null);
  const call = useCallback(async (method: "GET" | "POST") => {
    const r = await fetch(`${API_BASE}/api/eval`, { method, headers: consoleHeaders(), credentials: "same-origin" });
    return r.ok ? r.json() : { state: "error", result: null, error: `HTTP ${r.status}` };
  }, []);
  useEffect(() => { call("GET").then(setEv).catch(() => {}); }, [call]);
  useEffect(() => {
    if (ev?.state !== "running") return;
    const t = setTimeout(() => call("GET").then(setEv), 2000);
    return () => clearTimeout(t);
  }, [ev, call]);
  const res = ev?.result;
  return (
    <section className="mt-6">
      <StageTitle n={4} title="Score each setting">Nine judged requests, each with the destinations a travel expert would pick.</StageTitle>
      <div className="bg-white rounded-lg border border-slate-300 shadow-sm p-4">
        <div className="flex items-center gap-3">
          <button onClick={() => call("POST").then(setEv)} disabled={ev?.state === "running"}
            className="px-4 py-2 bg-slate-900 text-white rounded-lg text-sm font-semibold disabled:opacity-50 inline-flex items-center gap-2">
            {ev?.state === "running" && <Loader2 className="w-4 h-4 animate-spin" />}{res ? "Score again" : "Score the settings"}
          </button>
          <span className="text-xs text-slate-500">hit@1: the first result is a right answer. MRR: 1 / the rank of the first right answer, averaged. About 15 seconds.</span>
        </div>
        {ev?.error && <div className="text-sm text-red-600 mt-2">{ev.error}</div>}
        {res && (
          <div className="overflow-x-auto mt-3">
            <table className="text-xs w-full">
              <thead className="text-slate-500">
                <tr className="border-b border-slate-100">
                  <th className="text-left font-medium py-1.5 pr-3">Setting</th>
                  <th className="font-medium px-2">hit@1</th>
                  <th className="font-medium px-2">MRR</th>
                  {res.queries.map((q, i) => <th key={i} className="font-medium px-1 max-w-[90px] truncate" title={`${q.query}\nRight: ${q.relevant.join(", ")}\n${q.why}`}>Q{i + 1}</th>)}
                </tr>
              </thead>
              <tbody>
                {res.settings.map(s => (
                  <tr key={s.setting} className={`border-b border-slate-50 ${s.setting.includes("graph") ? "bg-emerald-50/40" : ""}`}>
                    <td className="py-1.5 pr-3 font-medium text-slate-800 whitespace-nowrap">{s.setting}</td>
                    <td className="px-2 text-center font-mono">{s.hit_at_1}/{res.queries.length}</td>
                    <td className="px-2 text-center font-mono">{s.mrr.toFixed(2)}</td>
                    {s.per_query.map((p, i) => (
                      <td key={i} className={`px-1 text-center whitespace-nowrap ${p.hit ? "text-emerald-700" : "text-red-600"}`} title={`${res.queries[i].query}\nFirst result: ${p.top ?? "none"}`}>
                        {p.hit ? "\u2713" : "\u2717"} <span className="text-slate-500">{p.top ?? "-"}</span>
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {!res.graph_ready && <p className="text-xs text-slate-500 mt-2">The graph rows appear after you build the graph in Lab 3, section 4.</p>}
            <p className="text-xs text-slate-500 mt-2">Hover Q1&ndash;Q9 to read each request and its right answers.</p>
          </div>
        )}
      </div>
    </section>
  );
}

function Move({ from, to }: { from: number; to: number }) {
  if (from === to) return <span className="inline-flex items-center text-xs text-slate-400"><Minus className="w-3 h-3" /></span>;
  return from > to
    ? <span className="inline-flex items-center text-xs text-emerald-700" title={`fusion rank ${from} → ${to}`}><ArrowUp className="w-3 h-3" />{from - to}</span>
    : <span className="inline-flex items-center text-xs text-red-600" title={`fusion rank ${from} → ${to}`}><ArrowDown className="w-3 h-3" />{to - from}</span>;
}

export default function HybridSearchPage() {
  const [query, setQuery] = useState(EXAMPLES[0].q);
  const [data, setData] = useState<Resp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [useGraph, setUseGraph] = useState(true);
  const [open, setOpen] = useState<string | null>(null);

  // Saved queries: the examples plus your own searches, kept in this browser. x removes one.
  type Saved = { label: string; q: string; tests?: string };
  const SAVED_KEY = "atlas-saved-queries";
  const [saved, setSaved] = useState<Saved[]>(EXAMPLES);
  useEffect(() => {
    try {
      const s = JSON.parse(localStorage.getItem(SAVED_KEY) || "null");
      // Saved examples take the current label and description, so renamed examples update
      if (Array.isArray(s)) setSaved(s.map((x: Saved) => EXAMPLES.find(e => e.q === x.q) ?? x));
    } catch { /* none saved */ }
  }, []);
  const keep = (list: Saved[]) => { setSaved(list); try { localStorage.setItem(SAVED_KEY, JSON.stringify(list)); } catch { /* private mode */ } };
  const remember = (q: string) => {
    const t = q.trim();
    if (!t || saved.some(x => x.q === t)) return;
    keep([...saved, { label: t.length > 40 ? t.slice(0, 38) + "\u2026" : t, q: t }]);
  };
  const selected = saved.find(x => x.q === query.trim());

  const run = useCallback(async (q: string) => {
    if (!q.trim()) return;
    setLoading(true);
    setError(null);
    setOpen(null);
    try {
      await ensureConsoleSession(API_BASE);
      const res = await fetch(`${API_BASE}/api/hybrid-search?q=${encodeURIComponent(q.trim())}`, { headers: consoleHeaders(), credentials: "same-origin" });
      if (res.status === 401) throw new Error("Open the Atlas site from AtlasAdventuresURL in Event outputs to use this page.");
      if (!res.ok) throw new Error(`Search failed (HTTP ${res.status})`);
      setData(await res.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      setLoading(false);
    }
  }, []);


  const graphOn = useGraph && (data ? data.graph_ready : true);
  const stage = data ? (graphOn ? data.with_graph! : data.without_graph) : null;
  const used = graphOn ? ["fuzzy", "fulltext", "vector", "graph"] : ["fuzzy", "fulltext", "vector"];
  const k = data?.rrf_k ?? 60;
  const other = data && data.graph_ready ? (graphOn ? data.without_graph : data.with_graph) : null;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header />
      <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
        <div>
          <h1 className="text-2xl font-bold">Hybrid Search</h1>
          <p className="text-slate-600 mt-1">
            The retrieval pipeline from Lab 3, run on your request: four retrievers, reciprocal rank fusion (RRF), then Cohere Rerank 3.5.
            Agent Kai calls this same pipeline as its <code className="text-sm bg-slate-100 px-1 rounded">search_destinations</code> tool.
          </p>
          <div className="mt-3 rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-2.5 text-sm text-indigo-900">
            <b>For Bob&apos;s trip:</b> start with <b>Bob&apos;s request</b>, then turn <b>Include the graph</b> off and on.
            Santorini stays first, but the reranker&apos;s relevance goes from about 0.19 to 0.74, because the graph adds the facts behind it:
            July, a family stay, an SUV and direct London flights.
          </div>
        </div>

        {/* Request */}
        <div className="bg-white rounded-lg border border-slate-300 shadow-sm p-4">
          <form onSubmit={e => { e.preventDefault(); remember(query); run(query); }} className="flex gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input value={query} onChange={e => setQuery(e.target.value)} maxLength={500}
                className="w-full pl-9 pr-3 py-2.5 border-2 border-slate-200 rounded-lg focus:outline-none focus:border-indigo-400" placeholder="Describe a trip" />
            </div>
            <button disabled={loading || !query.trim()} className="px-5 py-2.5 bg-indigo-600 text-white rounded-lg font-semibold disabled:opacity-50 inline-flex items-center gap-2">
              {loading && <Loader2 className="w-4 h-4 animate-spin" />} Search
            </button>
          </form>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-xs text-slate-500 mr-1">Saved:</span>
            {saved.map(e => {
              const on = query.trim() === e.q;
              return (
                <span key={e.q} title={e.tests ? `${e.q}\n\nTests: ${e.tests}` : e.q}
                  className={`inline-flex items-center rounded-full border text-sm transition-colors ${on ? "bg-purple-600 border-purple-600 text-white" : "bg-purple-50 border-purple-200 text-purple-700 hover:bg-purple-100"}`}>
                  <button type="button" onClick={() => { setQuery(e.q); run(e.q); }} className="pl-3 pr-1.5 py-1">{e.label}</button>
                  <button type="button" onClick={() => keep(saved.filter(x => x.q !== e.q))} aria-label={`Remove ${e.label}`}
                    className={`mr-1 rounded-full p-0.5 ${on ? "hover:bg-purple-700" : "hover:bg-purple-200"}`}><X className="w-3.5 h-3.5" /></button>
                </span>
              );
            })}
            {saved.length < EXAMPLES.length || EXAMPLES.some(x => !saved.some(y => y.q === x.q)) ? (
              <button type="button" onClick={() => keep([...EXAMPLES, ...saved.filter(x => !EXAMPLES.some(y => y.q === x.q))])}
                className="text-xs text-slate-500 hover:text-purple-700 underline">Reset examples</button>
            ) : null}
          </div>
          {selected?.tests && <div className="text-xs text-slate-500 mt-2"><span className="font-medium text-slate-600">Tests:</span> {selected.tests}</div>}
          <div className="flex items-center mt-3">
            <label className={`ml-auto flex items-center gap-2 text-sm ${data && !data.graph_ready ? "text-slate-400" : "text-slate-700"}`}
              title={data && !data.graph_ready ? "Build the graph in Lab 3, section 4" : "Compare the pipeline with and without the graph retriever"}>
              <input type="checkbox" role="switch" checked={graphOn} disabled={!!data && !data.graph_ready} onChange={e => setUseGraph(e.target.checked)} className="accent-emerald-600" />
              Include the graph
            </label>
          </div>
          {data && <div className="text-xs text-slate-400 mt-2">Whole run {data.total_ms.toLocaleString("en-US")} ms</div>}
          {error && <div className="text-sm text-red-600 mt-2">{error}</div>}
        </div>

        {!data && !loading && (
          <div className="bg-white rounded-lg border border-dashed border-slate-300 p-6 text-center text-slate-600">
            Pick a request above, or type your own and press <b>Search</b>. Each search calls Amazon Bedrock and Neptune, so it runs only when you ask.
          </div>
        )}
        {!data && loading && (
          <div className="flex items-center gap-2 text-slate-600"><Loader2 className="w-4 h-4 animate-spin" /> Running the four retrievers, fusion and rerank&hellip;</div>
        )}
        {data && <div className={loading ? "opacity-50 transition-opacity" : ""}>
          {/* 1 Retrieve */}
          <section className="mb-6">
            <StageTitle n={1} title="Retrieve">Each retriever ranks destinations its own way. Each one misses something the others catch.</StageTitle>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3">
              {RETRIEVERS.map(r => <RetrieverCard key={r.key} meta={r} data={data?.retrievers[r.key]} />)}
            </div>
          </section>

          {/* 2 Fuse */}
          <section className="mb-6">
            <StageTitle n={2} title="Fuse with RRF">
              score = &Sigma; 1 / ({k} + rank) over the lists that returned it{graphOn ? "" : " (graph left out)"}. Ranks count; raw scores don&apos;t.
            </StageTitle>
            <div className="bg-white rounded-lg border border-slate-300 shadow-sm overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-slate-700 bg-slate-100 border-b-2 border-slate-900">
                  <tr>
                    <th className="text-left font-medium px-3 py-2 w-10">#</th>
                    <th className="text-left font-medium px-3 py-2">Destination</th>
                    {used.map(u => <th key={u} className="font-medium px-2 py-2 text-center">{RETRIEVERS.find(r => r.key === u)!.name}</th>)}
                    <th className="text-right font-medium px-3 py-2">RRF score</th>
                  </tr>
                </thead>
                <tbody>
                  {stage?.fused.map((f, i) => (
                    <tr key={f.destination} className="border-b border-slate-900 last:border-0">
                      <td className="px-3 py-1.5 text-slate-400">{i + 1}</td>
                      <td className="px-3 py-1.5 font-medium">{f.destination}</td>
                      {used.map(u => <td key={u} className="px-2 py-1.5 text-center"><RankBadge retriever={u} rank={f.parts[u]} /></td>)}
                      <td className="px-3 py-1.5 text-right font-mono text-xs"
                        title={Object.values(f.parts).map(r => `1/(${k}+${r})`).join(" + ")}>{f.score.toFixed(4)}</td>
                    </tr>
                  ))}
                  {stage && stage.fused.length === 0 && <tr><td colSpan={used.length + 3} className="px-3 py-3 text-slate-500">No retriever returned a destination.</td></tr>}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-slate-500 mt-2">A destination found by several retrievers rises, even if none ranked it first. Hover a score to see its terms.</p>
          </section>

          {/* 3 Rerank */}
          <section>
            <StageTitle n={3} title="Rerank with Cohere Rerank 3.5">
              The reranker reads the request beside each candidate&apos;s card{graphOn ? " (description + graph facts)" : " (description)"} and reorders the top 20. It can&apos;t add a destination.
              {stage && <span className="text-slate-400"> {stage.rerank_ms.toLocaleString("en-US")} ms</span>}
            </StageTitle>
            {stage?.rerank_error && <div className="text-sm text-red-600 mb-2">Rerank failed: {stage.rerank_error}</div>}
            <div className="space-y-2">
              {stage?.final.map((f, i) => {
                const key = `${graphOn}-${f.destination}`;
                const isOpen = open === key || (open === null && i === 0);  // the top pick starts open
                return (
                  <div key={key} className={`bg-white rounded-lg border shadow-sm ${isOpen ? "border-indigo-300" : "border-slate-300"}`}>
                    <button onClick={() => setOpen(isOpen ? "none" : key)} className="w-full flex items-center gap-3 px-3 py-2.5 text-left">
                      {isOpen ? <ChevronDown className="w-4 h-4 text-slate-400" /> : <ChevronRight className="w-4 h-4 text-slate-400" />}
                      <span className="w-5 text-slate-400 text-sm">{i + 1}</span>
                      <span className="font-semibold w-36">{f.destination}</span>
                      <span className="flex-1 flex items-center gap-2">
                        <span className="h-2 rounded bg-indigo-500" style={{ width: `${Math.max(4, f.relevance * 100) * 2}px` }} />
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
                        <p className="text-slate-700 bg-slate-50 border border-slate-200 rounded p-2 text-xs leading-relaxed">{f.card}</p>
                        {graphOn && (
                          <div className="pt-1">
                            <div className="text-xs text-slate-500 mb-1">{f.destination} in the travel graph</div>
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
              <div className="mt-3 text-sm bg-emerald-50 border border-emerald-200 rounded-lg px-3 py-2 text-emerald-900">
                {graphOn ? "With" : "Without"} the graph, the top pick is <b>{stage.final[0].destination}</b> at relevance {stage.final[0].relevance.toFixed(3)}.{" "}
                {graphOn ? "Without" : "With"} it: <b>{other.final[0].destination}</b> at {other.final[0].relevance.toFixed(3)}.
              </div>
            )}
          </section>
        </div>}
        <Evaluation />
      </div>
    </div>
  );
}
