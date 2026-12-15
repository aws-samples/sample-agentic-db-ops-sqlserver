"use client";

import { useState, useEffect } from "react";
import Header from "../components/Header";
import FareSearchPanel from "../components/FareSearchPanel";
import ApprovalAudit from "../components/ApprovalAudit";
import { Cpu, Activity, AlertTriangle, Zap } from "lucide-react";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

// ===== COMPONENT =====
export default function DBOpsPage() {
  const [cpuData, setCpuData] = useState([25, 28, 30, 32, 35, 42, 55, 72, 87, 42]);
  const [metrics, setMetrics] = useState<any>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [alertsData, setAlertsData] = useState<any[]>([]);

  // Poll live RDS/SQL metrics every 5s.
  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/metrics`);
        const d = await res.json();
        if (!active) return;
        setMetrics(d);
        setMetricsError(d?.error ?? null);
        if (Array.isArray(d?.cpu?.series) && d.cpu.series.length) setCpuData(d.cpu.series);
        try {
          const ra = await fetch(`${API_BASE}/api/alerts`);
          const da = await ra.json();
          if (active && Array.isArray(da?.alerts)) setAlertsData(da.alerts);
        } catch {}
      } catch (e: any) {
        if (active) setMetricsError(e?.message || "fetch failed");
      }
    };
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

  const alertColor = (type: string) => {
    switch (type) {
      case "warning": return "border-l-yellow-500 bg-yellow-900/10";
      case "error": return "border-l-red-500 bg-red-900/10";
      case "info": return "border-l-blue-500 bg-blue-900/10";
      case "action": return "border-l-purple-500 bg-purple-900/10";
      case "approval": return "border-l-indigo-500 bg-indigo-900/10";
      case "success": return "border-l-emerald-500 bg-emerald-900/10";
      default: return "border-l-slate-500";
    }
  };

  const fsWorkers = Array.isArray(metrics?.faresearch)
    ? metrics.faresearch.reduce((n: number, r: any) => n + (r.workers || 0), 0)
    : null;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header />

      <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
        {/* Top: live metrics and the CPU chart side by side, kept compact */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 grid grid-cols-2 gap-3">
            <div className="bg-white rounded-xl border border-slate-200 p-3 text-center">
              <Cpu className="w-5 h-5 text-orange-400 mx-auto mb-1" />
              <p className={`text-2xl font-bold ${cpuColor(cpu)}`}>{cpu === null ? "n/a" : `${cpu}%`}</p>
              <p className="text-sm text-slate-500">CPU (live)</p>
              <p className="text-xs text-slate-400 mt-1" title="CloudWatch CPUUtilization, 1-minute data used by the 80% alarm">
                CloudWatch: {metrics?.cpu?.cloudwatch != null ? `${metrics.cpu.cloudwatch}%` : "n/a"}
              </p>
            </div>
            <div className="bg-white rounded-xl border border-slate-200 p-3 text-center">
              <AlertTriangle className="w-5 h-5 text-red-400 mx-auto mb-1" />
              <p className="text-2xl font-bold text-red-400">{fmt(metrics?.blocking)}</p>
              <p className="text-sm text-slate-500">Blocking</p>
            </div>
            <div className="bg-white rounded-xl border border-slate-200 p-3 text-center">
              <Activity className="w-5 h-5 text-blue-400 mx-auto mb-1" />
              <p className="text-2xl font-bold text-blue-400">{fmt(metrics?.qps)}</p>
              <p className="text-sm text-slate-500">QPS</p>
            </div>
            <div className="bg-white rounded-xl border border-slate-200 p-3 text-center min-w-0">
              <Zap className="w-5 h-5 text-emerald-400 mx-auto mb-1" />
              <p className="text-2xl font-bold text-emerald-400">{fsWorkers === null ? "n/a" : fsWorkers}</p>
              <p className="text-sm text-slate-500">FareSearch workers</p>
              {(metrics?.faresearch || []).length > 0 && (
                <ul className="mt-2 pt-2 border-t border-slate-100 space-y-1 text-left">
                  {(metrics?.faresearch || []).map((r: any) => (
                    <li key={r.key} className="flex items-center justify-between gap-2" title={`${r.proc} (${r.app})`}>
                      <span className="min-w-0">
                        <span className="block text-xs font-semibold text-slate-700 truncate">{r.name || r.key}</span>
                        <span className="block text-[11px] font-mono text-slate-500 truncate">{r.proc}</span>
                      </span>
                      <span className="shrink-0 text-xs font-bold text-emerald-700 bg-emerald-50 rounded-full px-2 py-0.5">
                        {r.workers}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="lg:col-span-7 bg-white rounded-xl border border-slate-200 p-3 flex flex-col">
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm font-bold text-slate-600">CPU utilization (last 10 min, sampled every 5 s)</span>
              <span className="text-sm text-slate-500">{metricsError ? "metrics unavailable" : `Peak: ${peak === null ? "n/a" : `${peak}%`}`}</span>
            </div>
            <div className="relative flex-1 min-h-[110px] flex items-end gap-px">
              <div className="absolute inset-x-0 border-t border-dashed border-red-300" style={{ bottom: "80%" }}>
                <span className="absolute right-0 -top-5 text-xs text-red-400">80% alarm</span>
              </div>
              {cpuData.map((v, i) => (
                <div
                  key={i}
                  className={`flex-1 rounded-sm transition-all ${v > 80 ? "bg-red-500" : v > 60 ? "bg-orange-500" : v > 40 ? "bg-yellow-500" : "bg-emerald-500"}`}
                  style={{ height: `${v}%` }}
                  title={`${v}%`}
                />
              ))}
            </div>
            <div className="flex justify-between mt-1 text-xs text-slate-500">
              <span>-10 min</span><span>-5 min</span><span>Now</span>
            </div>
          </div>
        </div>

        {/* Middle: alerts, then the approval history, both the full width */}
        <div className="bg-white rounded-xl border border-slate-200 p-4">
          <div className="flex items-center justify-between mb-3">
            <span className="text-sm font-bold text-slate-600">🔔 Real-time alerts</span>
            <span className="text-sm text-slate-500">{alertsData.length} events</span>
          </div>
          <div className="space-y-1.5 max-h-[200px] overflow-y-auto">
            {alertsData.length === 0 && <p className="text-sm text-slate-500">No alerts.</p>}
            {alertsData.map((alert, idx) => (
              <div key={idx} className={`border-l-2 px-3 py-2 rounded-r-lg text-sm ${alertColor(alert.type)}`}>
                <span className="text-slate-500 font-mono mr-2">{alert.time}</span>
                <span className="font-semibold text-slate-600 mr-1">[{alert.agent}]</span>
                <span className="text-slate-600">{alert.msg}</span>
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
