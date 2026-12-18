"use client";

import { useState, useEffect } from "react";
import Header from "../components/Header";
import FareSearchPanel from "../components/FareSearchPanel";
import ApprovalAudit from "../components/ApprovalAudit";
import { Cpu, Activity, AlertTriangle, Zap, Server, Bell } from "lucide-react";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

// ===== COMPONENT =====
export default function DBOpsPage() {
  const [cpuData, setCpuData] = useState<number[]>([]);
  const [metrics, setMetrics] = useState<any>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [alertsData, setAlertsData] = useState<any[]>([]);
  const [alertsLoaded, setAlertsLoaded] = useState(false);

  // Poll live RDS/SQL metrics every 5s.
  useEffect(() => {
    let active = true;
    // Metrics and alarms load in parallel, so the alarm list does not wait for the metrics call.
    const loadMetrics = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/metrics`);
        const d = await res.json();
        if (!active) return;
        setMetrics(d);
        setMetricsError(d?.error ?? null);
        if (Array.isArray(d?.cpu?.series) && d.cpu.series.length) setCpuData(d.cpu.series);
      } catch (e: any) {
        if (active) setMetricsError(e?.message || "fetch failed");
      }
    };
    const loadAlerts = async () => {
      try {
        const ra = await fetch(`${API_BASE}/api/alerts`);
        const da = await ra.json();
        if (active && Array.isArray(da?.alerts)) setAlertsData(da.alerts);
      } catch {}
      if (active) setAlertsLoaded(true);
    };
    const load = () => { loadMetrics(); loadAlerts(); };
    load();
    const t = setInterval(load, 5000);
    return () => { active = false; clearInterval(t); };
  }, []);

  const cpu = metrics?.cpu?.current ?? null;
  const peak = cpuData.length ? Math.max(...cpuData) : null;
  const fmt = (v: any) => (v === null || v === undefined ? "n/a" : v);
  const cpuColor = (v: number | null) =>
    v === null ? "text-slate-400"
      : v > 80 ? "text-red-500"
      : v > 60 ? "text-orange-400"
      : v > 40 ? "text-yellow-500"
      : "text-emerald-500";

  // Light row tint plus a matching status badge; the agent is a neutral chip.
  const alertColor = (type: string) => {
    switch (type) {
      case "warning": return "border-l-amber-400 bg-amber-50";
      case "error": return "border-l-red-400 bg-red-50";
      case "info": return "border-l-sky-400 bg-sky-50";
      case "action": return "border-l-violet-400 bg-violet-50";
      case "approval": return "border-l-emerald-400 bg-white";
      case "success": return "border-l-emerald-400 bg-white";
      default: return "border-l-slate-300 bg-white";
    }
  };
  const badgeColor = (type: string) => {
    switch (type) {
      case "warning": return "bg-amber-100 text-amber-800";
      case "error": return "bg-red-100 text-red-700";
      case "info": return "bg-sky-100 text-sky-700";
      case "action": return "bg-violet-100 text-violet-700";
      case "approval":
      case "success": return "bg-emerald-100 text-emerald-700";
      default: return "bg-slate-100 text-slate-600";
    }
  };

  const fsWorkers = Array.isArray(metrics?.faresearch)
    ? metrics.faresearch.reduce((n: number, r: any) => n + (r.workers || 0), 0)
    : null;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header />

      <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
        {/* Page title */}
        <div className="flex items-center gap-3 bg-gradient-to-r from-indigo-50 to-white border border-slate-200 rounded-2xl px-5 py-4 shadow-sm">
          <div className="rounded-xl p-2.5 bg-gradient-to-br from-indigo-500 to-purple-600 shrink-0"><Server className="w-5 h-5 text-white" aria-hidden="true" /></div>
          <div className="flex-1 min-w-0">
            <h2 className="text-xl font-extrabold text-slate-900 tracking-tight">SRE Dashboard</h2>
            <p className="text-sm text-slate-500">TravelHub on Amazon RDS for SQL Server: live load, alarms and approved changes.</p>
          </div>
          <span className={`inline-flex items-center gap-1.5 text-xs font-semibold rounded-full px-2.5 py-1 ${metricsError ? "bg-red-50 text-red-700" : "bg-emerald-50 text-emerald-700"}`}>
            <span className={`w-2 h-2 rounded-full ${metricsError ? "bg-red-500" : "bg-emerald-500 animate-pulse"}`} />
            {metricsError ? "Metrics unavailable" : "Live \u00b7 every 5 s"}
          </span>
        </div>

        {/* Live metrics and the CPU chart */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 grid grid-cols-2 gap-3">
            {[
              { icon: <Cpu className="w-4 h-4" />, tile: "bg-orange-50 text-orange-500", value: cpu === null ? "n/a" : `${cpu}%`, cls: cpuColor(cpu), label: "CPU (live)",
                sub: <span title="CloudWatch CPUUtilization, 1-minute data used by the 80% alarm">CloudWatch {metrics?.cpu?.cloudwatch != null ? `${metrics.cpu.cloudwatch}%` : "n/a"}</span> },
              { icon: <AlertTriangle className="w-4 h-4" />, tile: "bg-red-50 text-red-500", value: fmt(metrics?.blocking), cls: "text-red-500", label: "Blocking", sub: "blocked sessions" },
              { icon: <Activity className="w-4 h-4" />, tile: "bg-sky-50 text-sky-500", value: fmt(metrics?.qps), cls: "text-sky-600", label: "QPS", sub: "queries per second" },
            ].map(m => (
              <div key={m.label} className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
                <div className="flex items-center gap-2">
                  <span className={`rounded-lg p-1.5 ${m.tile}`}>{m.icon}</span>
                  <span className="text-sm font-semibold text-slate-600">{m.label}</span>
                </div>
                <p className={`text-3xl font-extrabold mt-2 tabular-nums ${m.cls}`}>{m.value}</p>
                <p className="text-xs text-slate-400 mt-0.5">{m.sub}</p>
              </div>
            ))}
            <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm min-w-0">
              <div className="flex items-center gap-2">
                <span className="rounded-lg p-1.5 bg-emerald-50 text-emerald-500"><Zap className="w-4 h-4" /></span>
                <span className="text-sm font-semibold text-slate-600">FareSearch workers</span>
              </div>
              <p className="text-3xl font-extrabold mt-2 tabular-nums text-emerald-600">{fsWorkers === null ? "n/a" : fsWorkers}</p>
              {(metrics?.faresearch || []).length > 0 && (
                <ul className="mt-2 pt-2 border-t border-slate-100 space-y-1.5">
                  {(metrics?.faresearch || []).map((r: any) => (
                    <li key={r.key} className="flex items-center justify-between gap-2" title={`${r.proc} (${r.app})`}>
                      <span className="min-w-0">
                        <span className="block text-xs font-semibold text-slate-700 truncate">{r.name || r.key}</span>
                        <code className="block text-[11px] text-indigo-700 truncate">{r.proc}</code>
                      </span>
                      <span className="shrink-0 text-xs font-bold text-emerald-700 bg-emerald-50 rounded-full px-2 py-0.5 tabular-nums">{r.workers}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="lg:col-span-7 bg-white rounded-2xl border border-slate-200 p-4 shadow-sm flex flex-col">
            <div className="flex items-center justify-between gap-2 mb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-800">CPU utilization</h3>
                <p className="text-xs text-slate-400">Last 10 minutes, sampled every 5 s</p>
              </div>
              <span className={`text-xs font-semibold rounded-full px-2.5 py-1 ${peak !== null && peak > 80 ? "bg-red-50 text-red-700" : "bg-slate-100 text-slate-600"}`}>
                {metricsError ? "metrics unavailable" : `Peak ${peak === null ? "n/a" : `${peak}%`}`}
              </span>
            </div>
            <div className="relative flex-1 min-h-[140px] flex items-end gap-px rounded-xl bg-slate-50 px-2 pt-2">
              {[25, 50, 75].map(g => <div key={g} className="absolute inset-x-2 border-t border-slate-200/70" style={{ bottom: `${g}%` }} />)}
              <div className="absolute inset-x-2 border-t-2 border-dashed border-red-300" style={{ bottom: "80%" }}>
                <span className="absolute right-0 -top-5 text-[11px] font-semibold text-red-500 bg-red-50 rounded px-1.5">80% alarm</span>
              </div>
              {cpuData.map((v, i) => (
                <div
                  key={i}
                  className={`relative flex-1 rounded-t transition-all ${v > 80 ? "bg-red-500" : v > 60 ? "bg-orange-400" : v > 40 ? "bg-amber-400" : "bg-gradient-to-t from-indigo-500 to-purple-400"}`}
                  style={{ height: `${v}%` }}
                  title={`${v}%`}
                />
              ))}
            </div>
            <div className="flex justify-between mt-1.5 text-[11px] text-slate-400">
              <span>-10 min</span><span>-5 min</span><span>Now</span>
            </div>
          </div>
        </div>

        {/* Alarm history, then the approval history, both the full width */}
        <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm">
          <div className="flex items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-2">
              <span className="rounded-lg p-1.5 bg-amber-50 text-amber-500"><Bell className="w-4 h-4" /></span>
              <h3 className="text-sm font-bold text-slate-800">Alarm history</h3>
              <span className="text-[11px] font-semibold rounded-full bg-indigo-50 text-indigo-700 px-2 py-0.5">{alertsData.length}</span>
            </div>
            <span className="text-xs text-slate-400">CloudWatch &middot; last 24 hours</span>
          </div>
          <div className="space-y-1.5 max-h-[200px] overflow-y-auto">
            {!alertsLoaded && <p className="text-sm text-slate-400">Loading alarms...</p>}
            {alertsLoaded && alertsData.length === 0 && <p className="text-sm text-slate-500">No alarms.</p>}
            {alertsData.map((alert, idx) => (
              <div key={idx} className={`flex items-start gap-2 border-l-4 border border-slate-100 px-3 py-2 rounded-r-lg text-sm ${alertColor(alert.type)}`}>
                <span className="text-slate-400 font-mono text-xs pt-0.5 shrink-0">{alert.time}</span>
                <span className="shrink-0 rounded px-1.5 py-0.5 text-xs font-semibold bg-slate-100 text-slate-700">{alert.agent}</span>
                {alert.status && (
                  <span className={`shrink-0 rounded px-1.5 py-0.5 text-xs font-semibold ${badgeColor(alert.type)}`}>{alert.status}</span>
                )}
                <span className="text-slate-700">{alert.msg}</span>
              </div>
            ))}
          </div>
        </div>

        {/* Every change an agent asked for, and who approved it */}
        <ApprovalAudit />

        {/* Load generator: the three FareSearch scenarios */}
        <FareSearchPanel />

        {/* Bottom: how to run a scenario */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 text-sm text-slate-700">
          <p className="font-bold text-slate-600 mb-1">How to run a scenario</p>
          <p className="text-slate-500 mb-3">
            Each FareSearch procedure on <span className="font-mono">dbo.SeatInventory</span> has a buggy release live. Run one at a time.
          </p>
          <ol className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {[
              <><span className="font-semibold">Start traffic</span> on one scenario above.</>,
              <>Wait for the 80% CPU alarm.</>,
              <>Investigate with AWS Ops Agent.</>,
              <><span className="font-semibold">Stop</span> traffic before the next scenario.</>,
            ].map((step, i) => (
              <li key={i} className="flex items-start gap-2 rounded-lg bg-slate-50 border border-slate-200 px-3 py-2">
                <span className="shrink-0 w-6 h-6 rounded-full bg-indigo-600 text-white text-xs font-bold flex items-center justify-center">{i + 1}</span>
                <span className="pt-0.5">{step}</span>
              </li>
            ))}
          </ol>
        </div>
      </div>
    </div>
  );
}
