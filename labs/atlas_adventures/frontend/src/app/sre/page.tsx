"use client";

import Header from "../components/Header";
import FareSearchPanel from "../components/FareSearchPanel";
import ApprovalAudit from "../components/ApprovalAudit";
import SreLive from "../components/SreLive";

// ===== COMPONENT =====
export default function DBOpsPage() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <Header />

      <div className="max-w-7xl mx-auto px-6 py-6 space-y-6">
        {/* Live load: KPI cards, the CPU chart and the CloudWatch alarm history */}
        <SreLive />

        {/* Every change an agent asked for, and who approved it */}
        <ApprovalAudit />

        {/* Load generator: the three FareSearch scenarios */}
        <FareSearchPanel />

        {/* Bottom: how to run a scenario */}
        <div className="rounded-2xl bg-slate-950 p-3">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-sm text-slate-200">
          <h3 className="text-sm font-semibold text-white mb-0.5">How a scenario runs</h3>
          <p className="text-xs text-slate-400 mb-3">
            Each FareSearch procedure on <span className="font-mono text-slate-200">dbo.SeatInventory</span> has a buggy release live. Run one at a time.
          </p>
          <ol className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {[
              <>Traffic is already running on all three procedures.</>,
              <>Each alarm fires when its procedure&apos;s reads per call climb.</>,
              <>An agent investigates and proposes a fix.</>,
              <>You approve it; it shows in <span className="font-semibold">Approval history</span>.</>,
            ].map((step, i) => (
              <li key={i} className="flex items-start gap-2 rounded-lg bg-slate-950/70 border border-slate-800 px-3 py-2">
                <span className="shrink-0 w-6 h-6 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 text-white text-xs font-medium flex items-center justify-center">{i + 1}</span>
                <span className="pt-0.5 text-slate-200 [&_.font-semibold]:font-medium [&_.font-semibold]:text-white">{step}</span>
              </li>
            ))}
          </ol>
        </div>
        </div>
      </div>
    </div>
  );
}
