"use client";

import { useState, useEffect } from "react";
import Link from "next/link";
import Header from "../components/Header";
import FareSearchPanel from "../components/FareSearchPanel";
import LabStepsPanel from "../components/LabStepsPanel";
import {
  Server, Cpu, Activity, AlertTriangle, CheckCircle2, Zap,
  TrendingUp, Clock, Play, Square, Brain, Database,
  RefreshCw, BarChart3, Shield, Flame,
} from "lucide-react";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

const ALERTS = [
  { time: "12:54:01", type: "warning", agent: "Health", msg: "CPU crossed 80% threshold (current: 87%)" },
  { time: "12:54:03", type: "error", agent: "Performance", msg: "Plan regression detected on sp_SearchFlightsByRoute (query_id: 847)" },
  { time: "12:54:05", type: "info", agent: "Performance", msg: "Root cause: Parameter sniffing — plan compiled for JFK→LHR, reused for all routes" },
  { time: "12:54:07", type: "action", agent: "Actions", msg: "Recommending: Add OPTION(RECOMPILE) hint or force plan_id 12" },
  { time: "12:54:08", type: "approval", agent: "Supervisor", msg: "Approved: Force plan_id 12 via sp_query_store_force_plan (low risk)" },
  { time: "12:54:10", type: "success", agent: "Actions", msg: "Fix applied. Monitoring recovery..." },
  { time: "12:54:15", type: "success", agent: "Health", msg: "CPU dropped to 42%. Latency recovered: 450ms → 28ms" },
];

const REMEDIATION_TRACE = [
  { step: "Think", content: "CPU at 87% correlates with spike in sp_SearchFlightsByRoute executions. Checking Query Store for plan regression.", icon: "🧠" },
  { step: "Act", content: "EXEC get_query_store_top_queries @hours_back=1, @metric='cpu' → Found query_id 847 with avg_cpu_ms: 340 (was 12ms yesterday)", icon: "🔧" },
  { step: "Observe", content: "Plan compiled at 09:00 for JFK→LHR (2 rows). Now executing for all routes (avg 50K rows). Hash match spilling to TempDB.", icon: "👁️" },
  { step: "Evaluate", content: "Confidence: 94%. Root cause confirmed: parameter sniffing. Best fix: force good plan (plan_id 12) or add recompile hint.", icon: "⚖️" },
  { step: "Fix", content: "EXEC sp_query_store_force_plan @query_id=847, @plan_id=12 — Applied. CPU recovering.", icon: "✅" },
];

// ===== COMPONENT =====
export default function DBOpsPage() {
  const [cpuData, setCpuData] = useState([25, 28, 30, 32, 35, 42, 55, 72, 87, 42]);
  const [expandedAlert, setExpandedAlert] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState<"labsteps" | "faresearch">("faresearch");
  const [metrics, setMetrics] = useState<any>(null);
  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [alertsData, setAlertsData] = useState<any[]>([]);
  const [remediation, setRemediation] = useState<any>(null);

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
        try {
          const rr = await fetch(`${API_BASE}/api/remediation`);
          const dr = await rr.json();
          if (active) setRemediation(dr);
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

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Header */}
      <Header />

      <div className="max-w-7xl mx-auto px-6 py-6">
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">

          {/* LEFT: Lab steps and FareSearch */}
          <div className="col-span-5 space-y-4">
            {/* Tabs */}
            <div className="flex gap-1 bg-white rounded-lg p-1">
              {(["labsteps", "faresearch"] as const).map((tab) => (
                <button
                  key={tab}
                  onClick={() => setActiveTab(tab)}
                  className={`flex-1 px-3 py-2 rounded-md text-xs font-medium transition-colors capitalize ${
                    activeTab === tab ? "bg-indigo-50 text-indigo-700 border border-indigo-200" : "text-slate-500 hover:text-slate-800"
                  }`}
                >
                  {tab === "labsteps" && "🧪 Lab steps"}
                  {tab === "faresearch" && "✈ FareSearch"}
                </button>
              ))}
            </div>

            {/* Lab steps Tab */}
            {activeTab === "labsteps" && <LabStepsPanel />}

            {/* FareSearch Tab */}
            {activeTab === "faresearch" && <FareSearchPanel />}

          </div>

          {/* RIGHT: Metrics + Alerts + Remediation */}
          <div className="col-span-7 space-y-4">
            {/* Metrics Cards */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
              <div className="bg-white rounded-lg border border-slate-200 p-4 text-center">
                <Cpu className="w-4 h-4 text-orange-400 mx-auto mb-1" />
                <p className={`text-2xl font-bold ${cpuColor(cpu)}`}>{cpu === null ? "n/a" : `${cpu}%`}</p>
                <p className="text-[10px] text-slate-500">CPU</p>
              </div>
              <div className="bg-white rounded-lg border border-slate-200 p-4 text-center">
                <AlertTriangle className="w-4 h-4 text-red-400 mx-auto mb-1" />
                <p className="text-2xl font-bold text-red-400">{fmt(metrics?.blocking)}</p>
                <p className="text-[10px] text-slate-500">Blocking</p>
              </div>
              <div className="bg-white rounded-lg border border-slate-200 p-4 text-center">
                <Activity className="w-4 h-4 text-blue-400 mx-auto mb-1" />
                <p className="text-2xl font-bold text-blue-400">{fmt(metrics?.qps)}</p>
                <p className="text-[10px] text-slate-500">QPS</p>
              </div>
              <div className="bg-white rounded-lg border border-slate-200 p-4 text-center">
                <Zap className="w-4 h-4 text-emerald-400 mx-auto mb-1" />
                <p className="text-2xl font-bold text-emerald-400">
                  {Array.isArray(metrics?.faresearch)
                    ? metrics.faresearch.reduce((n: number, r: any) => n + (r.workers || 0), 0)
                    : "n/a"}
                </p>
                <p className="text-[10px] text-slate-500">FareSearch workers</p>
                {(metrics?.faresearch || []).map((r: any) => (
                  <p key={r.key} className="text-[10px] font-mono text-slate-600 truncate" title={r.app}>
                    {r.proc} × {r.workers}
                  </p>
                ))}
              </div>
            </div>

            {/* CPU Chart */}
            <div className="bg-white rounded-lg border border-slate-200 p-4">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-bold text-slate-500">CPU Utilization (last 10 min)</span>
                <span className="text-xs text-slate-500">{metricsError ? "metrics unavailable" : `Peak: ${peak === null ? "n/a" : `${peak}%`}`}</span>
              </div>
              <div className="flex items-end gap-1 h-16">
                {cpuData.map((v, i) => (
                  <div
                    key={i}
                    className={`flex-1 rounded-sm transition-all ${v > 80 ? "bg-red-500" : v > 60 ? "bg-orange-500" : v > 40 ? "bg-yellow-500" : "bg-emerald-500"}`}
                    style={{ height: `${v}%` }}
                  />
                ))}
              </div>
              <div className="flex justify-between mt-1 text-[9px] text-slate-600">
                <span>-10min</span><span>-5min</span><span>Now</span>
              </div>
            </div>

            {/* Alerts Feed */}
            <div className="bg-white rounded-lg border border-slate-200 p-4">
              <div className="flex items-center justify-between mb-3">
                <span className="text-xs font-bold text-slate-500">🔔 Real-Time Alerts</span>
                <span className="text-[10px] text-slate-500">{alertsData.length} events</span>
              </div>
              <div className="space-y-1.5 max-h-[180px] overflow-y-auto">
                {alertsData.map((alert, idx) => (
                  <div
                    key={idx}
                    className={`border-l-2 px-3 py-2 rounded-r-lg text-xs ${alertColor(alert.type)}`}
                  >
                    <span className="text-slate-500 font-mono mr-2">{alert.time}</span>
                    <span className="font-semibold text-slate-600 mr-1">[{alert.agent}]</span>
                    <span className="text-slate-600">{alert.msg}</span>
                  </div>
                ))}
              </div>
            </div>

            {/* Remediation Trace */}
            <div className="bg-white rounded-lg border border-slate-200 p-4">
              <div className="flex items-center gap-2 mb-3">
                <Brain className="w-4 h-4 text-purple-400" />
                <span className="text-xs font-bold text-slate-500">Agent Remediation Trace</span>
                <span className="ml-auto text-[10px] bg-emerald-900/30 text-emerald-400 px-2 py-0.5 rounded">{remediation?.status || "monitoring"}</span>
              </div>
              <div className="space-y-2">
                {(remediation?.steps || []).map((step: any, idx: number) => (
                  <div key={idx} className="flex gap-3 items-start">
                    <span className="text-sm shrink-0 text-purple-400 font-bold">{idx + 1}</span>
                    <div>
                      <span className="text-[10px] font-bold text-purple-400 uppercase">{step.step}</span>
                      <p className="text-xs text-slate-600 mt-0.5">{step.content}</p>
                    </div>
                  </div>
                ))}
              </div>

              {/* Before/After */}
              <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div className="bg-red-900/20 rounded-lg p-3 border border-red-800/30 text-center">
                  <p className="text-[10px] text-red-400 font-bold uppercase">Peak</p>
                  <p className="text-lg font-bold text-red-400">{remediation?.cpu_before != null ? `${remediation.cpu_before}%` : "n/a"}</p>
                  <p className="text-[10px] text-slate-500">CPU before</p>
                </div>
                <div className="bg-emerald-900/20 rounded-lg p-3 border border-emerald-800/30 text-center">
                  <p className="text-[10px] text-emerald-400 font-bold uppercase">Now</p>
                  <p className="text-lg font-bold text-emerald-400">{remediation?.cpu_after != null ? `${remediation.cpu_after}%` : "n/a"}</p>
                  <p className="text-[10px] text-slate-500">CPU after</p>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
