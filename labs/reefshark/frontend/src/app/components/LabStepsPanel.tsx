"use client";

import { useEffect, useState } from "react";
import { Play, RefreshCw } from "lucide-react";
import { consoleHeaders, ensureConsoleSession } from "./consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

type Step = {
  id: string;
  lab: string;
  title: string;
  note: string;
  last: { status: string; exit_code: number | null; started: string; finished: string | null } | null;
};

const badge = (status?: string) => {
  if (!status) return "bg-slate-100 text-slate-500";
  if (status === "running") return "bg-amber-100 text-amber-700";
  if (status === "succeeded") return "bg-emerald-100 text-emerald-700";
  if (status.startsWith("finished")) return "bg-slate-100 text-slate-600";
  return "bg-red-100 text-red-700";
};

export default function LabStepsPanel() {
  const [steps, setSteps] = useState<Step[]>([]);
  const [running, setRunning] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [log, setLog] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [authorized, setAuthorized] = useState(true);

  const refresh = async (step: string | null = selected) => {
    try {
      const r = await fetch(`${API_BASE}/api/labs`, { credentials: "same-origin" });
      const j = await r.json();
      setSteps(j.steps || []);
      setRunning(j.running);
      const show = step || j.running;
      if (show) {
        const s = await fetch(`${API_BASE}/api/labs/status?step=${encodeURIComponent(show)}`, {
          headers: consoleHeaders(), credentials: "same-origin",
        });
        if (s.ok) {
          const sj = await s.json();
          setLog(sj.log || "");
        } else if (s.status === 401) {
          setAuthorized(false);
        }
      }
    } catch {}
  };

  useEffect(() => {
    ensureConsoleSession(API_BASE).then(setAuthorized);
    refresh();
    const t = setInterval(() => refresh(), 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  const run = async (id: string) => {
    setMessage(null);
    setSelected(id);
    const r = await fetch(`${API_BASE}/api/labs/${encodeURIComponent(id)}/run`, {
      method: "POST", headers: consoleHeaders(), credentials: "same-origin",
    });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) setMessage(j.detail || `Request failed (${r.status})`);
    refresh(id);
  };

  const labs = Array.from(new Set(steps.map((s) => s.lab)));

  return (
    <div className="space-y-3">
      <div className="text-[11px] text-slate-600 bg-white border border-slate-200 rounded-lg p-3">
        Run a lab step here instead of pasting it into the terminal. Each button runs one fixed step from the
        lab guide as your Code Editor user, one step at a time, and shows its output below.
      </div>
      {!authorized && (
        <div className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3">
          Not authorized: open this console from the workshop&apos;s Load Runner link (it includes the token),
          or open Code Editor from the workshop&apos;s Code Editor URL in this browser, then reload.
        </div>
      )}
      {message && <div className="text-[11px] text-slate-700 bg-slate-100 rounded-lg p-2">{message}</div>}

      {labs.map((lab) => (
        <div key={lab} className="bg-white rounded-lg border border-slate-200 p-3 space-y-2">
          <div className="text-xs font-bold">{lab}</div>
          {steps.filter((s) => s.lab === lab).map((s) => (
            <div key={s.id} className="flex items-center gap-2">
              <button
                disabled={!!running}
                onClick={() => run(s.id)}
                className="flex items-center gap-1 bg-indigo-600 hover:bg-indigo-500 text-white px-2 py-1 rounded text-[11px] font-semibold disabled:opacity-40"
                title={s.note}
              >
                <Play className="w-3 h-3" /> Run
              </button>
              <button onClick={() => { setSelected(s.id); refresh(s.id); }} className="text-left flex-1 min-w-0">
                <div className="text-[11px] font-medium truncate">{s.title}</div>
                {s.note && <div className="text-[10px] text-slate-500 truncate">{s.note}</div>}
              </button>
              <span className={`text-[10px] font-semibold px-2 py-0.5 rounded ${badge(running === s.id ? "running" : s.last?.status)}`}>
                {running === s.id ? "running" : s.last?.status || "not run"}
              </span>
            </div>
          ))}
        </div>
      ))}

      {(selected || running) && (
        <div className="bg-slate-900 rounded-lg p-3">
          <div className="flex items-center justify-between mb-2">
            <span className="text-[11px] font-semibold text-slate-200">
              Output: {steps.find((s) => s.id === (selected || running))?.title}
            </span>
            <button onClick={() => refresh()} className="text-slate-300 hover:text-white" aria-label="Refresh output">
              <RefreshCw className="w-3 h-3" />
            </button>
          </div>
          <pre className="text-[10px] text-emerald-200 whitespace-pre-wrap max-h-72 overflow-y-auto">{log || "(no output yet)"}</pre>
        </div>
      )}
    </div>
  );
}
