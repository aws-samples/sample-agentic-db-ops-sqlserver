"use client";

import { useEffect, useState } from "react";
import { Play, Square, AlertTriangle, Wrench } from "lucide-react";
import { consoleHeaders, ensureConsoleSession } from "./consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

type Scenario = {
  key: string;
  name: string;
  proc: string;
  app: string;
  endpoint: string;
  situation: string;
  anti_pattern: string;
  regression_version: string;
  fix_version: string;
  workers: number;
  release?: { Version: string; Kind: string; Ticket?: string; AppliedAt: string } | null;
  stats?: { execution_count: number; avg_reads: number; avg_cpu_ms: number; cached_time: string } | null;
  last_job?: { job: string; outcome: string } | null;
};

export default function FareSearchPanel() {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [workers, setWorkers] = useState<Record<string, number>>({ seatmap: 20, lookup: 20, hold: 20 });
  const [busy, setBusy] = useState<string | null>(null);
  const [hasToken, setHasToken] = useState(true);

  const refresh = async () => {
    try {
      const r = await fetch(`${API_BASE}/api/faresearch/status`);
      const j = await r.json();
      setScenarios(j.scenarios || []);
      setError(j.error || null);
    } catch (e: any) {
      setError(String(e));
    }
  };

  useEffect(() => {
    ensureConsoleSession(API_BASE).then(setHasToken);
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, []);

  const post = async (label: string, path: string, body: object = {}) => {
    setBusy(label);
    setMessage(null);
    try {
      const r = await fetch(`${API_BASE}/api/faresearch/${path}`, {
        method: "POST", headers: consoleHeaders(), body: JSON.stringify(body),
      });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) setMessage(j.detail || `Request failed (${r.status})`);
      else if (j.error) setMessage(j.error);
      else if (j.job) setMessage(`Started SQL Server Agent job "${j.job}"`);
      await refresh();
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-3">
      <div className="text-[11px] text-slate-600 bg-white border border-slate-200 rounded-lg p-3">
        <span className="font-semibold">FareSearch API</span> runs three stored procedures against
        <span className="font-mono"> dbo.SeatInventory</span> in TravelHub. For each scenario:
        <span className="font-semibold"> 1 · Start traffic</span> (the fast version barely moves CPU),
        <span className="font-semibold"> 2 · Ship release</span> to introduce the T-SQL anti-pattern (reads per call jump
        and CPU crosses the 80% alarm within a few minutes), then
        <span className="font-semibold"> 3 · Apply fix</span> to recover.
      </div>

      {!hasToken && (
        <div className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3">
          If the buttons return &quot;Not authorized&quot;, open Code Editor from the workshop&apos;s Code Editor URL
          first (in this browser), then reload this page. You can also open this page with
          <span className="font-mono"> ?tkn=&lt;your Code Editor token&gt;</span> added to the URL.
        </div>
      )}
      {message && <div className="text-[11px] text-slate-700 bg-slate-100 rounded-lg p-2">{message}</div>}
      {error && <div className="text-[11px] text-red-700 bg-red-50 rounded-lg p-2">Status unavailable: {error}</div>}

      {scenarios.map((sc) => {
        const regressed = sc.release?.Kind === "regression";
        return (
          <div key={sc.key} className="bg-white rounded-lg border border-slate-200 p-3 space-y-2">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-xs font-bold">
                  {sc.name} <span className="font-mono font-normal text-slate-500">({sc.proc})</span>
                </div>
                <div className="text-[10px] text-slate-500">{sc.situation}</div>
              </div>
              <span className={`text-[10px] font-semibold px-2 py-0.5 rounded ${regressed ? "bg-red-100 text-red-700" : "bg-emerald-100 text-emerald-700"}`}>
                {sc.release ? `${sc.release.Version} ${sc.release.Kind}` : "not set up"}
              </span>
            </div>

            <div className="grid grid-cols-4 gap-2 text-[10px]">
              <div><div className="text-slate-500">Workers</div><div className="font-mono">{sc.workers}</div></div>
              <div><div className="text-slate-500">Reads/call</div><div className="font-mono">{sc.stats?.avg_reads ?? "n/a"}</div></div>
              <div><div className="text-slate-500">CPU ms/call</div><div className="font-mono">{sc.stats?.avg_cpu_ms ?? "n/a"}</div></div>
              <div><div className="text-slate-500">App name</div><div className="font-mono truncate">{sc.app}</div></div>
            </div>
            {sc.workers > 0 && !regressed && (
              <div className="text-[10px] text-indigo-700 bg-indigo-50 rounded px-2 py-1">
                Traffic is running on the fast version. Click <span className="font-semibold">2 · Ship release {sc.regression_version}</span> to
                introduce the regression and drive CPU up.
              </div>
            )}
            {sc.workers > 0 && regressed && (
              <div className="text-[10px] text-red-700 bg-red-50 rounded px-2 py-1">
                Release {sc.regression_version} is live. Watch reads per call and CPU climb, let the alarm fire, then click
                <span className="font-semibold"> 3 · Apply fix {sc.fix_version}</span>.
              </div>
            )}
            {sc.last_job && (
              <div className="text-[10px] text-slate-500">Last release job: {sc.last_job.job} ({sc.last_job.outcome})</div>
            )}

            <div className="flex flex-wrap items-center gap-2">
              <input
                type="number" min={1} max={40} value={workers[sc.key] ?? 20}
                onChange={(e) => setWorkers({ ...workers, [sc.key]: Number(e.target.value) })}
                className="w-14 text-[11px] border border-slate-300 rounded px-1 py-1"
                aria-label={`${sc.name} workers`}
              />
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-start`, `${sc.key}/start`, { workers: workers[sc.key] ?? 20 })}
                className="flex items-center gap-1 bg-emerald-600 hover:bg-emerald-500 text-white px-2 py-1 rounded text-[11px] font-semibold disabled:opacity-50"
              >
                <Play className="w-3 h-3" /> 1 · Start traffic
              </button>
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-stop`, `${sc.key}/stop`)}
                className="flex items-center gap-1 bg-slate-600 hover:bg-slate-500 text-white px-2 py-1 rounded text-[11px] font-semibold disabled:opacity-50"
              >
                <Square className="w-3 h-3" /> Stop
              </button>
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-reg`, `${sc.key}/release`, { kind: "regression" })}
                className="flex items-center gap-1 bg-red-600 hover:bg-red-500 text-white px-2 py-1 rounded text-[11px] font-semibold disabled:opacity-50"
                title={sc.anti_pattern}
              >
                <AlertTriangle className="w-3 h-3" /> 2 · Ship release {sc.regression_version}
              </button>
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-fix`, `${sc.key}/release`, { kind: "fix" })}
                className="flex items-center gap-1 bg-indigo-600 hover:bg-indigo-500 text-white px-2 py-1 rounded text-[11px] font-semibold disabled:opacity-50"
              >
                <Wrench className="w-3 h-3" /> 3 · Apply fix {sc.fix_version}
              </button>
            </div>
          </div>
        );
      })}

      {scenarios.length > 0 && (
        <button
          disabled={!!busy}
          onClick={() => post("all-stop", "all/stop")}
          className="w-full flex items-center justify-center gap-1 bg-red-600/80 hover:bg-red-500 text-white px-3 py-2 rounded-lg text-xs font-semibold disabled:opacity-50"
        >
          <Square className="w-3 h-3" /> Stop all FareSearch traffic
        </button>
      )}
    </div>
  );
}
