"use client";

import { useEffect, useState } from "react";
import { Play, Square, Wrench } from "lucide-react";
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
  release?: { Version: string; Kind: string; Ticket?: string; AppliedAt: string } | null;
  stats?: { execution_count: number; avg_reads: number; avg_cpu_ms: number; cached_time: string } | null;
};

export default function FareSearchPanel() {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [workers, setWorkers] = useState<Record<string, number>>({ seatmap: 4, lookup: 7, hold: 8 });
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
      <div className="text-sm text-slate-700 bg-white border border-slate-200 rounded-xl p-4 leading-relaxed">
        <p>
          <span className="font-semibold">FareSearch API</span> runs three stored procedures against
          <span className="font-mono"> dbo.SeatInventory</span> in TravelHub. A recent release of each procedure
          introduced a T-SQL anti-pattern. Run one scenario at a time:
        </p>
        <ol className="list-decimal ml-5 mt-2 space-y-1">
          <li>Click <span className="font-semibold">Start traffic</span>.</li>
          <li>Watch reads per call and CPU climb until the 80% CPU alarm fires.</li>
          <li>Start an investigation in AWS Ops Agent and let it find the root cause.</li>
          <li>Click <span className="font-semibold">Apply fix</span> and confirm CPU recovers, then click <span className="font-semibold">Stop</span>. Seat hold has no fix button: click <span className="font-semibold">Stop</span>.</li>
        </ol>
      </div>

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
        const regressed = sc.release?.Kind === "regression";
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
                <span className={`text-xs font-semibold px-2.5 py-1 rounded-full ${regressed ? "bg-red-100 text-red-700" : "bg-emerald-100 text-emerald-700"}`}>
                  {sc.release ? `${sc.release.Version} ${sc.release.Kind}` : "not set up"}
                </span>
                <span className="text-xs font-medium px-2.5 py-1 rounded-full bg-amber-100 text-amber-800">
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
                ["Reads/call", sc.stats?.avg_reads?.toLocaleString() ?? "n/a"],
                ["CPU ms/call", sc.stats?.avg_cpu_ms ?? "n/a"],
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
                AWS Ops Agent investigate, then {sc.key === "hold" ? "click Stop" : <>click <span className="font-semibold">Apply fix {sc.fix_version}</span></>}.
              </div>
            )}
            {sc.release?.Kind === "fix" && (
              <div className="text-sm text-emerald-800 bg-emerald-50 rounded-lg px-3 py-2">
                Fix {sc.fix_version} is live.{" "}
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
              {sc.key !== "hold" && (
              <button
                disabled={!!busy}
                onClick={() => post(`${sc.key}-fix`, `${sc.key}/release`, { kind: "fix" })}
                className="flex items-center gap-1.5 bg-indigo-600 hover:bg-indigo-500 text-white px-3 py-1.5 rounded-lg text-sm font-semibold disabled:opacity-50"
              >
                <Wrench className="w-4 h-4" /> Apply fix {sc.fix_version}
              </button>
              )}
            </div>
          </div>
        );
      })}
      </div>

      {scenarios.length > 0 && (
        <button
          disabled={!!busy}
          onClick={() => post("all-stop", "all/stop")}
          className="w-full flex items-center justify-center gap-2 bg-red-600 hover:bg-red-500 text-white px-4 py-2.5 rounded-xl text-sm font-semibold disabled:opacity-50"
        >
          <Square className="w-4 h-4" /> Stop all FareSearch traffic
        </button>
      )}
    </div>
  );
}
