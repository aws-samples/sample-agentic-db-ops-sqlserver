"use client";

import { useEffect, useState } from "react";
import { Play, Square } from "lucide-react";
import { consoleHeaders, ensureConsoleSession } from "./consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

type Scenario = {
  key: string;
  name: string;
  proc: string;
  app: string;
  endpoint: string;
  situation: string;
  change?: string;
  anti_pattern: string;
  regression_version: string;
  fix_version: string;
  workers: number;
  live_matches_release?: boolean | null;
  release?: { Version: string; Kind: string; Ticket?: string; AppliedAt: string } | null;
  stats?: { execution_count: number; avg_reads: number; avg_cpu_ms: number; cached_time: string } | null;
};

export default function FareSearchPanel() {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [workers, setWorkers] = useState<Record<string, number>>({ seatmap: 7, lookup: 7, hold: 7 });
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
    <div className="space-y-4">
      {!hasToken && (
        <div className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-4">
          If the buttons return &quot;Not authorized&quot;, open Code Editor from the workshop&apos;s Code Editor URL
          first (in this browser), then reload this page. You can also open this page with
          <span className="font-mono"> ?tkn=&lt;your Code Editor token&gt;</span> added to the URL.
        </div>
      )}
      {message && <div className="text-sm text-slate-700 bg-slate-100 rounded-lg p-3">{message}</div>}
      {error && <div className="text-sm text-red-700 bg-red-50 rounded-lg p-3">Status unavailable: {error}</div>}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
      {scenarios.map((sc) => {
        const changedOutside = sc.live_matches_release === false;
        const regressed = sc.release?.Kind === "regression" && !changedOutside;
        const running = sc.workers > 0;
        return (
          <div
            key={sc.key}
            className={`bg-white rounded-xl border p-4 space-y-3 flex flex-col ${running ? "border-indigo-300 ring-1 ring-indigo-100" : "border-slate-200"}`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <h3 className="text-base font-bold text-slate-900">{sc.name}</h3>
                <div className="font-mono text-sm text-slate-500">{sc.proc}</div>
              </div>
              <div className="flex flex-col items-end gap-1 shrink-0">
                <span className={`text-xs font-semibold px-2.5 py-1 rounded-full ${changedOutside ? "bg-emerald-500 text-white" : regressed ? "bg-red-100 text-red-700" : "bg-emerald-100 text-emerald-700"}`}>
                  {changedOutside ? "changed outside a release" : sc.release ? `${sc.release.Version} ${sc.release.Kind}` : "not set up"}
                </span>
                <span className="text-xs font-medium px-2.5 py-1 rounded-full bg-[#FDB813] text-slate-900">
                  {sc.anti_pattern}
                </span>
              </div>
            </div>

            <div className="text-sm text-slate-700 leading-relaxed space-y-1">
              <p>{sc.situation}</p>
              {sc.change && <p className="text-slate-600">{sc.change}</p>}
            </div>

            <div className="grid grid-cols-2 gap-2">
              {[
                ["Workers", sc.workers],
                ["Reads/call (last min)", sc.stats?.avg_reads != null ? sc.stats.avg_reads.toLocaleString() : "idle"],
                ["CPU ms/call (last min)", sc.stats?.avg_cpu_ms ?? "idle"],
                ["App name", sc.app],
              ].map(([label, value]) => (
                <div key={label as string} className="bg-slate-50 rounded-lg px-3 py-2 min-w-0">
                  <div className="text-xs text-slate-500">{label}</div>
                  <div className="font-mono text-sm font-semibold text-slate-800 truncate" title={String(value)}>{value}</div>
                </div>
              ))}
            </div>

            {running && regressed && (
              <div className="text-sm text-red-700 bg-red-50 rounded-lg px-3 py-2">
                Release {sc.regression_version} is live. Watch reads per call and CPU climb, let the alarm fire and
                AWS Ops Agent investigate, then click <span className="font-semibold">Stop</span>.
              </div>
            )}
            {(sc.release?.Kind === "fix" || changedOutside) && (
              <div className="text-sm text-emerald-800 bg-emerald-50 rounded-lg px-3 py-2">
                {changedOutside ? "The procedure was changed outside a release (for example by the Action Agent)." : `Fix ${sc.fix_version} is live.`}{" "}
                <button
                  disabled={!!busy}
                  onClick={() => post(`${sc.key}-reg`, `${sc.key}/release`, { kind: "regression" })}
                  className="underline font-semibold disabled:opacity-50"
                >
                  Reinstate release {sc.regression_version}
                </button>{" "}
                to run the scenario again.
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2 mt-auto pt-1">
              <label className="flex items-center gap-2 text-sm text-slate-600">
                Workers
                <input
                  type="number" min={1} max={40} value={workers[sc.key] ?? 7}
                  onChange={(e) => setWorkers({ ...workers, [sc.key]: Number(e.target.value) })}
                  className="w-16 text-sm border border-slate-300 rounded-lg px-2 py-1.5"
                  aria-label={`${sc.name} workers`}
                />
              </label>
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-start`, `${sc.key}/start`, { workers: workers[sc.key] ?? 7 })}
                className="flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white px-3 py-1.5 rounded-lg text-sm font-semibold disabled:opacity-50"
              >
                <Play className="w-4 h-4" /> Start traffic
              </button>
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-stop`, `${sc.key}/stop`)}
                className="flex items-center gap-1.5 bg-slate-600 hover:bg-slate-500 text-white px-3 py-1.5 rounded-lg text-sm font-semibold disabled:opacity-50"
              >
                <Square className="w-4 h-4" /> Stop
              </button>
            </div>
          </div>
        );
      })}
      </div>

      {scenarios.length > 0 && (
        <button
          disabled={!!busy}
          onClick={() => post("all-stop", "all/stop")}
          className="w-full flex items-center justify-center gap-2 bg-slate-800 hover:bg-slate-700 text-white px-4 py-2.5 rounded-xl text-sm font-semibold disabled:opacity-50"
        >
          <Square className="w-4 h-4" /> Stop all FareSearch traffic
        </button>
      )}
    </div>
  );
}
