"use client";

// Hybrid Search: the Lab 3 retrieval pipeline, one stage at a time.
// 1 Retrieve (fuzzy, full-text, vector in SQL Server; graph in Neptune), 2 Fuse (RRF), 3 Rerank (Cohere).
// Every value on the page comes from the run; nothing is scripted.

import { useState, useEffect, useCallback, type ReactNode } from "react";
import { Loader2, Search, ArrowUp, ArrowDown, Minus, ChevronDown, ChevronRight } from "lucide-react";
import Header from "../components/Header";
import { consoleHeaders, ensureConsoleSession } from "../components/consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

const EXAMPLES = [
  { label: "Julie's request", q: "Eco-friendly beach trip in Santorni for my family in July, flying from London. Kids love being in the water, and we need a rental car for our gear." },
  { label: "Surf lessons", q: "Surf lessons for the kids in July, direct flights from London and an SUV for the boards" },
  { label: "Penguins", q: "See penguins with the kids in December" },
  { label: "Ski + kids club", q: "Ski holiday with a kids club in January" },
  { label: "Typo: Kyto", q: "Temples and gardens in Kyto in spring" },
];

type Fact = { fact: string; source: string };
type Hit = { destination: string; record?: string | null; rank: number; score: number | string | null; facts?: Fact[] };
type Retriever = { hits: Hit[]; ms: number; state: "ok" | "error" | "not_built" | "unavailable"; error?: string; linked?: { kind: string; concept: string; label: string }[] };
type Fused = { destination: string; score: number; parts: Record<string, number> };
type Final = { destination: string; record: string; relevance: number; fused_rank: number; parts: Record<string, number>; card: string; facts: Fact[] };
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
const COLOR: Record<string, { text: string; bg: string; border: string }> = {
  sky: { text: "text-sky-700", bg: "bg-sky-50", border: "border-sky-200" },
  amber: { text: "text-amber-700", bg: "bg-amber-50", border: "border-amber-200" },
  purple: { text: "text-purple-700", bg: "bg-purple-50", border: "border-purple-200" },
  emerald: { text: "text-emerald-700", bg: "bg-emerald-50", border: "border-emerald-200" },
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
    <div className={`bg-white rounded-lg border ${c.border} p-3 flex flex-col`}>
      <div className="flex items-center justify-between">
        <h3 className={`text-sm font-bold ${c.text}`}>{meta.name}</h3>
        {data && data.state === "ok" && <span className="text-xs text-slate-400">{data.ms.toLocaleString("en-US")} ms</span>}
      </div>
      <div className="text-[11px] text-slate-500 font-mono mt-0.5">{meta.where}</div>
      <div className="text-xs text-slate-600 mt-1">Finds {meta.finds}</div>
      {meta.key === "graph" && data?.linked && data.linked.length > 0 && (
        <div className="mt-2">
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
      <ol className="mt-2 space-y-1 text-sm flex-1">
        {!data && <li className="text-slate-400 text-xs">&hellip;</li>}
        {data?.state === "not_built" && <li className="text-xs text-slate-500">The graph isn&apos;t built yet. You build it in Lab 3, section 4 Graphs.</li>}
        {(data?.state === "error" || data?.state === "unavailable") && <li className="text-xs text-red-600" title={data.error}>Not available: {data.error}</li>}
        {data?.state === "ok" && data.hits.length === 0 && (
          <li className="text-xs text-slate-500">{meta.key === "fuzzy" ? "No destination name in the request" : "No match"}</li>
        )}
        {data?.hits.map(h => (
          <li key={h.destination} className="flex items-center gap-2">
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

  const run = useCallback(async (q: string) => {
    if (!q.trim()) return;
    setLoading(true);
    setError(null);
    setOpen(null);
    try {
      await ensureConsoleSession(API_BASE);
      const res = await fetch(`${API_BASE}/api/hybrid-search?q=${encodeURIComponent(q.trim())}`, { headers: consoleHeaders(), credentials: "same-origin" });
      if (res.status === 401) throw new Error("Open the Atlas site from LoadRunnerURL in Event outputs to use this page.");
      if (!res.ok) throw new Error(`Search failed (HTTP ${res.status})`);
      setData(await res.json());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Search failed");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { run(EXAMPLES[0].q); }, [run]);

  const graphOn = useGraph && !!data?.graph_ready;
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
        </div>

        {/* Request */}
        <div className="bg-white rounded-lg border border-slate-200 p-4">
          <form onSubmit={e => { e.preventDefault(); run(query); }} className="flex gap-2">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input value={query} onChange={e => setQuery(e.target.value)} maxLength={500}
                className="w-full pl-9 pr-3 py-2.5 border-2 border-slate-200 rounded-lg focus:outline-none focus:border-indigo-400" placeholder="Describe a trip" />
            </div>
            <button disabled={loading || !query.trim()} className="px-5 py-2.5 bg-indigo-600 text-white rounded-lg font-semibold disabled:opacity-50 inline-flex items-center gap-2">
              {loading && <Loader2 className="w-4 h-4 animate-spin" />} Search
            </button>
          </form>
          <div className="flex flex-wrap items-center gap-2 mt-3">
            <span className="text-xs text-slate-500">Try:</span>
            {EXAMPLES.map(e => (
              <button key={e.label} onClick={() => { setQuery(e.q); run(e.q); }} title={e.q}
                className="text-xs border border-slate-200 rounded-full px-3 py-1 hover:border-indigo-300 hover:text-indigo-700">{e.label}</button>
            ))}
            <label className={`ml-auto flex items-center gap-2 text-sm ${data && !data.graph_ready ? "text-slate-400" : "text-slate-700"}`}
              title={data && !data.graph_ready ? "Build the graph in Lab 3, section 4" : "Compare the pipeline with and without the graph retriever"}>
              <input type="checkbox" role="switch" checked={graphOn} disabled={!data?.graph_ready} onChange={e => setUseGraph(e.target.checked)} className="accent-emerald-600" />
              Include the graph
            </label>
          </div>
          {data && <div className="text-xs text-slate-400 mt-2">Whole run {data.total_ms.toLocaleString("en-US")} ms</div>}
          {error && <div className="text-sm text-red-600 mt-2">{error}</div>}
        </div>

        <div className={loading ? "opacity-50 transition-opacity" : ""}>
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
            <div className="bg-white rounded-lg border border-slate-200 overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-slate-500 border-b border-slate-100">
                  <tr>
                    <th className="text-left font-medium px-3 py-2 w-10">#</th>
                    <th className="text-left font-medium px-3 py-2">Destination</th>
                    {used.map(u => <th key={u} className="font-medium px-2 py-2 text-center">{RETRIEVERS.find(r => r.key === u)!.name}</th>)}
                    <th className="text-right font-medium px-3 py-2">RRF score</th>
                  </tr>
                </thead>
                <tbody>
                  {stage?.fused.map((f, i) => (
                    <tr key={f.destination} className="border-b border-slate-50 last:border-0">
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
                const isOpen = open === key;
                return (
                  <div key={key} className="bg-white rounded-lg border border-slate-200">
                    <button onClick={() => setOpen(isOpen ? null : key)} className="w-full flex items-center gap-3 px-3 py-2.5 text-left">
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
                        <p className="text-slate-700 bg-slate-50 rounded p-2 text-xs leading-relaxed">{f.card}</p>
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
        </div>
      </div>
    </div>
  );
}
