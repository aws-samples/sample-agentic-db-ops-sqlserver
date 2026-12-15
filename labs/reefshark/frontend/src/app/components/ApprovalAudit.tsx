"use client";

import { Fragment, useEffect, useState } from "react";
import { consoleHeaders, ensureConsoleSession } from "./consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

type Row = {
  request_id: string; requested: string; requested_by: string; action: string; risk: string;
  sql: string; reason: string; decision: string; decided: string;
  approval_id: string; ran: string; result: string; decided_via?: string;
};

const DECISION: Record<string, string> = {
  approved: "text-emerald-700 bg-emerald-50", rejected: "text-red-700 bg-red-50",
  pending: "text-amber-700 bg-amber-50", expired: "text-slate-600 bg-slate-100",
};

// Approval history: every database change an agent asked for, the SQL, who approved or rejected it
// (here on the dashboard, or by email) and when, and whether it ran. Read from the
// dbops-approval-requests table, which keeps each record. Pending requests can be decided here.
export default function ApprovalAudit() {
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [generated, setGenerated] = useState<{ id: string; minutes: number } | null>(null);
  const [genError, setGenError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [decideError, setDecideError] = useState<string | null>(null);

  const decide = async (r: Row, decision: "approve" | "reject") => {
    const verb = decision === "approve" ? "Approve" : "Reject";
    if (!window.confirm(`${verb} ${r.request_id}?\n\n${r.action}${r.risk ? " (" + r.risk + ")" : ""}\n\n${r.sql || "(no SQL)"}`)) return;
    setBusy(r.request_id); setDecideError(null);
    try {
      const res = await fetch(`${API_BASE}/api/approvals/${encodeURIComponent(r.request_id)}/${decision}`,
                              { method: "POST", headers: consoleHeaders(), credentials: "same-origin" });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(d?.detail || `HTTP ${res.status}`);
      setRows((rs) => rs.map((x) => x.request_id === r.request_id ? { ...x, decision: d.status, decided_via: "SRE dashboard" } : x));
    } catch (e: any) {
      setDecideError(e?.message || "could not record the decision");
    } finally {
      setBusy(null);
    }
  };

  const generate = async () => {
    setGenError(null); setCopied(false);
    try {
      const r = await fetch(`${API_BASE}/api/approvals/generate`, { method: "POST", headers: consoleHeaders(), credentials: "same-origin" });
      const d = await r.json();
      if (!r.ok) throw new Error(d?.detail || `HTTP ${r.status}`);
      setGenerated({ id: d.approval_id, minutes: d.valid_minutes });
    } catch (e: any) {
      setGenError(e?.message || "could not generate an approval ID");
    }
  };
  const copy = async () => {
    if (!generated) return;
    try { await navigator.clipboard.writeText(generated.id); setCopied(true); } catch {}
  };

  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const r = await fetch(`${API_BASE}/api/approvals`, { headers: consoleHeaders(), credentials: "same-origin" });
        if (r.status === 401 || r.status === 403) { if (active) setError("Open the dashboard from SREDashboardURL to see approvals."); return; }
        const d = await r.json();
        if (!active) return;
        setRows(Array.isArray(d?.approvals) ? d.approvals : []);
        setError(d?.error ?? null);
      } catch (e: any) {
        if (active) setError(e?.message || "fetch failed");
      }
    };
    ensureConsoleSession(API_BASE).finally(load);
    const t = setInterval(load, 5000);
    return () => { active = false; clearInterval(t); };
  }, []);

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4">
      <div className="flex items-center justify-between mb-3">
        <span className="text-sm font-bold text-slate-600">🧾 Approval history</span>
        <span className="text-sm text-slate-500">{rows.length} requests</span>
      </div>
      <div className="flex flex-wrap items-center gap-3 mb-3 bg-slate-50 border border-slate-200 rounded-lg p-3">
        <button onClick={generate}
                className="text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg px-4 py-2">
          Generate approval ID
        </button>
        {generated && (
          <>
            <span className="font-mono text-sm font-bold text-slate-800">{generated.id}</span>
            <button onClick={copy} className="text-xs font-semibold text-blue-700 border border-blue-300 rounded px-2 py-1 hover:bg-blue-50">
              {copied ? "Copied" : "Copy"}
            </button>
            <span className="text-xs text-slate-500">Paste it on the approval page. Valid for {generated.minutes} minutes, for one request.</span>
          </>
        )}
        {!generated && !genError && <span className="text-xs text-slate-500">Approve or reject a pending request below, or paste this ID on the approval page from the email.</span>}
        {genError && <span className="text-xs text-red-600">{genError}</span>}
      </div>
      {error && <p className="text-sm text-slate-500 mb-2">{error}</p>}
      {decideError && <p className="text-sm text-red-600 mb-2">{decideError}</p>}
      {!error && rows.length === 0 && <p className="text-sm text-slate-500">No approval requests yet.</p>}
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-slate-900 bg-[#FDB813] border-b border-[#FDB813] [&>th:first-child]:pl-3 [&>th:first-child]:rounded-l-md [&>th:last-child]:rounded-r-md">
                <th className="py-2 pr-3">Request</th>
                <th className="py-2 pr-3">Approval ID</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">By</th>
                <th className="py-2 pr-3">Change</th>
                <th className="py-2 pr-3">Decision</th>
                <th className="py-2 pr-3">Approved at</th>
                <th className="py-2 pr-3">Ran</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <Fragment key={r.request_id}>
                  <tr className="border-b border-slate-100 align-top cursor-pointer hover:bg-slate-50"
                      onClick={() => setOpen(open === r.request_id ? null : r.request_id)} title="Show the SQL">
                    <td className="py-2 pr-3 font-mono text-xs text-slate-600">{r.request_id}</td>
                    <td className="py-2 pr-3 font-mono text-xs text-slate-600">{r.approval_id || "—"}</td>
                    <td className="py-2 pr-3 font-mono text-slate-600">{r.requested}</td>
                    <td className="py-2 pr-3 text-slate-600">{r.requested_by || "Action Agent"}</td>
                    <td className="py-2 pr-3 text-slate-700">
                      <span className="font-semibold">{r.action}</span>
                      {r.risk && <span className="ml-2 text-xs text-slate-500">{r.risk}</span>}
                    </td>
                    <td className="py-2 pr-3">
                      <span className={`text-xs font-bold rounded-full px-2 py-0.5 ${DECISION[r.decision] || "text-slate-600 bg-slate-100"}`}>{r.decision}</span>
                      {r.decision === "pending" && (
                        <span className="ml-2 inline-flex gap-1" onClick={(e) => e.stopPropagation()}>
                          <button disabled={busy === r.request_id} onClick={() => decide(r, "approve")}
                                  className="text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 rounded px-2 py-0.5">
                            Approve
                          </button>
                          <button disabled={busy === r.request_id} onClick={() => decide(r, "reject")}
                                  className="text-xs font-semibold text-red-700 border border-red-300 hover:bg-red-50 disabled:opacity-50 rounded px-2 py-0.5">
                            Reject
                          </button>
                        </span>
                      )}
                      {r.decided_via && r.decision !== "pending" && <span className="ml-2 text-xs text-slate-500">via {r.decided_via}</span>}
                    </td>
                    <td className="py-2 pr-3 font-mono text-slate-600">{r.decided || "—"}</td>
                    <td className="py-2 pr-3 font-mono text-slate-600">
                      {r.ran ? `${r.ran} ${r.result === "success" ? "✓" : r.result ? "✗" : ""}` : "—"}
                    </td>
                  </tr>
                  {open === r.request_id && (
                    <tr className="border-b border-slate-100">
                      <td colSpan={8} className="py-2">
                        {r.reason && <p className="text-xs text-slate-600 mb-1">{r.reason}</p>}
                        <pre className="text-xs bg-slate-50 border border-slate-200 rounded p-2 whitespace-pre-wrap">{r.sql || "(no SQL)"}</pre>
                        <p className="text-xs text-slate-500 mt-1">
                          {r.result && r.result !== "success" ? ` · ${r.result}` : ""}
                        </p>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
