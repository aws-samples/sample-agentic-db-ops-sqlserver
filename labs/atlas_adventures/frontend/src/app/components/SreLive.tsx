'use client';

// SRE Dashboard live section: header, KPI cards, the 30-sample CPU chart and the CloudWatch
// alarm history. Reads /app/api/metrics and /app/api/alerts every 5 s.
import React, { useEffect, useMemo, useState } from 'react';

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || '/app';

export interface CpuSample {
  timestamp: string;
  cpu: number; // 0 - 100
  source: 'enhanced_monitoring' | 'sql_estimate';
}

interface AlertRow {
  time: string;
  agent: string;
  status?: string;
  type: string;
  msg: string;
}

function getOceanSlateBarClasses(sample: CpuSample): string {
  const isFallback = sample.source === 'sql_estimate';

  // Alert (>= 80%)
  if (sample.cpu >= 80) {
    return isFallback
      ? 'bg-orange-500/35 border border-dashed border-orange-400 hover:bg-orange-500/55'
      : 'bg-gradient-to-t from-orange-600/85 to-orange-400 hover:brightness-110';
  }

  // Elevated (50% - 79%)
  if (sample.cpu >= 50) {
    return isFallback
      ? 'bg-sky-400/35 border border-dashed border-sky-300 hover:bg-sky-400/55'
      : 'bg-gradient-to-t from-sky-500/85 to-sky-300 hover:brightness-110';
  }

  // Healthy (< 50%)
  return isFallback
    ? 'bg-indigo-500/35 border border-dashed border-indigo-400 hover:bg-indigo-500/55'
    : 'bg-gradient-to-t from-indigo-600/85 to-indigo-400 hover:brightness-110';
}

const fmtPct = (v: number | null | undefined) => (v == null ? 'n/a' : `${Number(v).toFixed(1)}%`);
const fmtNum = (v: number | null | undefined) => (v == null ? 'n/a' : String(v));

export default function SreLive() {
  const [metrics, setMetrics] = useState<any>(null);
  const [alerts, setAlerts] = useState<AlertRow[]>([]);
  const [alertsLoaded, setAlertsLoaded] = useState(false);
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let isMounted = true;

    const fetchMetrics = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/metrics`, { cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();
        if (isMounted) {
          setMetrics(json);
          setError(json?.error ? 'Metrics partly unavailable' : null);
        }
      } catch {
        if (isMounted) setError('Unable to reach /app/api/metrics');
      }
    };
    const fetchAlerts = async () => {
      try {
        const res = await fetch(`${API_BASE}/api/alerts`, { cache: 'no-store' });
        const json = await res.json();
        if (isMounted && Array.isArray(json?.alerts)) setAlerts(json.alerts);
      } catch {}
      if (isMounted) setAlertsLoaded(true);
    };

    const load = () => { fetchMetrics(); fetchAlerts(); };
    load();
    const interval = setInterval(load, 5000);
    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, []);

  const samples: CpuSample[] = (Array.isArray(metrics?.cpu?.samples) ? metrics.cpu.samples : []).slice(-30);
  const paddedSamples: (CpuSample | null)[] = [
    ...Array(Math.max(0, 30 - samples.length)).fill(null),
    ...samples,
  ];

  const peakCpu = useMemo(() => {
    if (!samples.length) return null;
    return Math.max(...samples.map((s) => s.cpu));
  }, [samples]);

  const cpuLive: number | null = metrics?.cpu?.current ?? null;
  const cloudWatchCpu: number | null = metrics?.cpu?.cloudwatch ?? null;
  const blocking: number | null = metrics?.blocking ?? null;
  const qps: number | null = metrics?.qps ?? null;

  // Booking API load: workers per FareSearch procedure (rows only for scenarios that are running)
  const rows: any[] = Array.isArray(metrics?.faresearch) ? metrics.faresearch : [];
  const count = (proc: string) => rows.find((r) => r.proc === proc)?.workers ?? 0;
  const storedProcs = [
    { label: 'Seat map', proc: 'usp_GetSeatMap', count: count('usp_GetSeatMap') },
    { label: 'Flight lookup', proc: 'usp_FindSeatsByFlight', count: count('usp_FindSeatsByFlight') },
    { label: 'Seat hold', proc: 'usp_HoldSeat', count: count('usp_HoldSeat') },
  ];
  const apiTotal = storedProcs.reduce((n, p) => n + p.count, 0);
  const maxProcCount = Math.max(1, ...storedProcs.map((p) => p.count));

  const isCpuAlarm = (cpuLive ?? 0) >= 80;
  const isBlockingWarn = (blocking ?? 0) > 0;
  const hoveredSample = hoveredIdx !== null ? paddedSamples[hoveredIdx] : null;

  return (
    <div className="rounded-2xl bg-slate-950 p-3 text-slate-100">
      <div className="space-y-3">
        {/* Unified Dark Header */}
        <header className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/90 px-4 py-2.5 shadow-sm">
          <div className="flex items-center gap-3.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-400 ring-1 ring-indigo-500/30">
              <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M4 7h16M4 12h16M4 17h16" />
              </svg>
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight text-white">SRE Dashboard</h1>
              <p className="text-xs text-slate-400">
                TravelHub on SQL Server: live load, alarms, and approved changes
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {error && (
              <span className="rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 text-xs text-orange-300">
                {error}
              </span>
            )}
            <div className="flex items-center gap-2 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-3 py-1 text-xs font-medium text-emerald-400">
              <span className="h-2 w-2 animate-pulse rounded-full bg-emerald-400" />
              Live · every 5 s
            </div>
          </div>
        </header>

        {/* KPI cards (2 x 2) on the left, the CPU chart on the right */}
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        <div className="grid grid-cols-2 gap-3">
          {/* 1. CPU (live) */}
          <div
            className={`relative overflow-hidden rounded-xl border bg-slate-900 p-3 transition-colors ${
              isCpuAlarm ? 'border-orange-500/50 shadow-[0_0_24px_rgba(249,115,22,0.1)]' : 'border-slate-800'
            }`}
          >
            <div className={`absolute inset-x-0 top-0 h-0.5 ${isCpuAlarm ? 'bg-orange-500' : 'bg-indigo-500'}`} />
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">CPU (live)</span>
              {isCpuAlarm && (
                <span className="rounded-full bg-orange-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-orange-400 ring-1 ring-orange-500/30">
                  ALARM
                </span>
              )}
            </div>
            <div className={`mt-1 font-mono text-2xl font-bold tracking-tight ${isCpuAlarm ? 'text-orange-400' : 'text-white'}`}>
              {fmtPct(cpuLive)}
            </div>
            <div className="mt-1 text-xs text-slate-400" title="CloudWatch CPUUtilization, 1-minute data used by the 80% alarm">
              CloudWatch <span className="font-mono text-slate-300">{fmtPct(cloudWatchCpu)}</span>
            </div>
          </div>

          {/* 2. Blocking */}
          <div
            className={`relative overflow-hidden rounded-xl border bg-slate-900 p-3 transition-colors ${
              isBlockingWarn ? 'border-amber-500/40' : 'border-slate-800'
            }`}
          >
            <div className={`absolute inset-x-0 top-0 h-0.5 ${isBlockingWarn ? 'bg-amber-400' : 'bg-emerald-500'}`} />
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">Blocking</span>
              {isBlockingWarn && (
                <span className="rounded-full bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold text-amber-300 ring-1 ring-amber-500/30">
                  WARNING
                </span>
              )}
            </div>
            <div className={`mt-1 font-mono text-2xl font-bold tracking-tight ${isBlockingWarn ? 'text-amber-400' : 'text-emerald-400'}`}>
              {fmtNum(blocking)}
            </div>
            <div className="mt-1 text-xs text-slate-400">blocked sessions</div>
          </div>

          {/* 3. QPS */}
          <div className="relative overflow-hidden rounded-xl border border-slate-800 bg-slate-900 p-3">
            <div className="absolute inset-x-0 top-0 h-0.5 bg-sky-400" />
            <span className="text-xs font-medium text-slate-400">QPS</span>
            <div className="mt-1 font-mono text-2xl font-bold tracking-tight text-sky-400">{fmtNum(qps)}</div>
            <div className="mt-1 text-xs text-slate-400">queries per second</div>
          </div>

          {/* 4. Booking API Load with Horizontal Mini-Bars */}
          <div className="relative overflow-hidden rounded-xl border border-slate-800 bg-slate-900 p-3">
            <div className="absolute inset-x-0 top-0 h-0.5 bg-indigo-400" />
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-slate-400">Booking API load</span>
              <span className="font-mono text-lg font-bold text-white">{apiTotal}</span>
            </div>

            <div className="mt-1.5 space-y-1.5">
              {storedProcs.map((item) => {
                const barWidth = Math.round((item.count / maxProcCount) * 100);
                return (
                  <div key={item.proc} className="space-y-1">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="truncate font-mono text-slate-300" title={item.label}>
                        {item.proc}
                      </span>
                      <span className="font-mono font-semibold text-slate-200">{item.count}</span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                      <div style={{ width: `${barWidth}%` }} className="h-full rounded-full bg-indigo-400 transition-all duration-300" />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>

        {/* 30-Bar CPU Utilization Chart */}
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-3">
          {/* Chart Header */}
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex items-center gap-2.5">
                <h2 className="text-sm font-semibold text-white">CPU utilization</h2>
                <span className="rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-0.5 font-mono text-[11px] font-medium text-slate-300">
                  Peak {peakCpu === null ? 'n/a' : `${peakCpu.toFixed(0)}%`}
                </span>
              </div>
              <p className="mt-0.5 text-xs text-slate-400">30-sample rolling window, sampled every 5 s</p>
            </div>

            {/* Live Hover Readout & Legend */}
            <div className="flex flex-wrap items-center gap-4 text-[11px] text-slate-400">
              {hoveredSample && (
                <div className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 font-mono text-xs text-slate-200">
                  <span className="font-bold text-white">{hoveredSample.cpu.toFixed(1)}%</span>
                  {' · '}
                  <span className="text-slate-400">
                    {hoveredSample.source === 'enhanced_monitoring' ? 'Enhanced Monitoring' : 'SQL Fallback'}
                  </span>
                </div>
              )}

              <span className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-indigo-500" />
                Enhanced Monitoring
              </span>
              <span className="flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs border border-dashed border-indigo-400 bg-indigo-500/35" />
                SQL Fallback
              </span>
            </div>
          </div>

          {/* Plot with Left Y-Axis Gutter */}
          <div className="flex gap-3">
            {/* Y-Axis Labels */}
            <div className="relative h-40 w-14 select-none text-right font-mono text-[10px] text-slate-500">
              <span className="absolute right-0 top-0 -translate-y-1/2">100%</span>
              <span className="absolute right-0 top-[20%] -translate-y-1/2 font-semibold text-orange-400">80% alarm</span>
              <span className="absolute right-0 top-[50%] -translate-y-1/2">50%</span>
              <span className="absolute bottom-0 right-0 translate-y-1/2">0%</span>
            </div>

            {/* Bar Container */}
            <div
              onMouseLeave={() => setHoveredIdx(null)}
              className="relative h-40 flex-1 rounded-xl border border-slate-800/90 bg-slate-950/75 px-3"
            >
              {/* Gridlines */}
              <div className="pointer-events-none absolute inset-0 z-10">
                <div style={{ top: '20%' }} className="absolute w-full border-t border-dashed border-orange-400/80" />
                <div style={{ top: '50%' }} className="absolute w-full border-t border-slate-800/80" />
              </div>

              {/* 30-Bar Flexbox Row */}
              <div className="relative z-0 flex h-full items-end gap-1.5 pt-1">
                {paddedSamples.map((sample, idx) => {
                  if (!sample) {
                    return <div key={`empty-${idx}`} className="h-[2%] flex-1 rounded-t-xs bg-slate-800/40" />;
                  }
                  const heightPct = Math.min(Math.max(sample.cpu, 3), 100);
                  const isHovered = hoveredIdx === idx;

                  return (
                    <div
                      key={`${sample.timestamp}-${idx}`}
                      onMouseEnter={() => setHoveredIdx(idx)}
                      style={{ height: `${heightPct}%` }}
                      className={`flex-1 cursor-pointer rounded-t-xs transition-all duration-200 ${getOceanSlateBarClasses(sample)} ${
                        isHovered ? 'ring-2 ring-white/80' : ''
                      }`}
                    />
                  );
                })}
              </div>
            </div>
          </div>

          {/* X-Axis Labels */}
          <div className="mt-1.5 flex justify-between pl-16 font-mono text-[10px] text-slate-500">
            <span>-2.5 min</span>
            <span>-1.25 min</span>
            <span className="text-slate-300">Now</span>
          </div>
        </div>

        </div>

        {/* Bottom Section: Alarm History (CloudWatch, last 24 hours) */}
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-3">
          <div className="mb-2 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Alarm history</h3>
            <span className="text-xs text-slate-400">CloudWatch · last 24 hours · threshold ≥ 80% CPU</span>
          </div>

          {!alertsLoaded ? (
            <p className="text-xs text-slate-500">Loading alarms...</p>
          ) : alerts.length === 0 ? (
            <p className="text-xs text-slate-500">No alarms.</p>
          ) : (
            <div className="max-h-[108px] divide-y divide-slate-800/80 overflow-y-auto pr-1" title="Older alarms: scroll">
              {alerts.map((alarm, idx) => {
                // "Alarm cleared" also contains "Alarm", so match the verb.
                const cleared = /cleared/i.test(alarm.status || '');
                const fired = !cleared && (/fired/i.test(alarm.status || '') || alarm.type === 'error');
                return (
                  <div key={idx} className="flex h-9 items-center justify-between gap-3 text-xs">
                    <div className="flex min-w-0 items-center gap-3">
                      {alarm.status && (
                        <span
                          className={`w-28 shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 text-center text-xs font-medium ${
                            cleared ? 'bg-emerald-600 text-white ring-1 ring-emerald-400/60'
                              : fired ? 'bg-orange-600 text-white ring-1 ring-orange-400/60'
                              : 'bg-slate-700 text-slate-200 ring-1 ring-slate-600'
                          }`}
                        >
                          {alarm.status}
                        </span>
                      )}
                      <span className="shrink-0 whitespace-nowrap font-mono text-slate-300">{alarm.time}</span>
                      <span className={`truncate ${cleared ? 'text-emerald-300' : 'text-slate-300'}`} title={alarm.msg}>{alarm.msg}</span>
                    </div>
                    <span className="shrink-0 whitespace-nowrap font-mono text-slate-400">{alarm.agent}</span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
