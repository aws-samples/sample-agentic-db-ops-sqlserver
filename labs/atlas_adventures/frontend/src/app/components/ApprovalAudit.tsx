"use client";

import { Fragment, useEffect, useState } from "react";
import { consoleHeaders, ensureConsoleSession } from "./consoleToken";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE || "/app";

type Row = {
  request_id: string; requested: string; requested_by: string; action: string; risk: string;
  sql: string; reason: string; decision: string; decided: string;
  approval_id: string; ran: string; result: string; decided_via?: string;
  requested_identity?: string; request_prompt?: string; decided_by?: string; approved_by?: string;
};

type Operator = { username: string; name: string };

const DECISION: Record<string, string> = {
  approved: "text-white bg-emerald-600 ring-1 ring-emerald-400/60",
  auto_approved: "text-white bg-emerald-600 ring-1 ring-emerald-400/60",
  pending: "text-slate-900 bg-amber-400 ring-1 ring-amber-300/60",
  rejected: "text-white bg-orange-600 ring-1 ring-orange-400/60",
  blocked: "text-white bg-orange-600 ring-1 ring-orange-400/60",
  expired: "text-slate-200 bg-slate-700 ring-1 ring-slate-600",
  cancelled: "text-slate-200 bg-slate-700 ring-1 ring-slate-600",
};

// Risk level next to the change: LOW sky, MEDIUM amber, HIGH orange, solid so they read on the dark card.
const RISK: Record<string, string> = {
  LOW: "text-white bg-sky-600 ring-1 ring-sky-400/60",
  MEDIUM: "text-slate-900 bg-amber-400 ring-1 ring-amber-300/60",
  HIGH: "text-white bg-orange-600 ring-1 ring-orange-400/60",
};

// "alice via SRE dashboard" -> "alice"; the channel has its own column.
const approver = (r: Row) => r.decided_by || (r.approved_by || "").replace(/ via .*$/, "") || "—";
// Every approval has an APR- ID; older rows may still hold placeholder text instead.
const approvalId = (r: Row) => (r.approval_id?.startsWith("APR-") ? r.approval_id : "—");
// Where the decision was made: SRE dashboard, email, terminal, the risk policy or a blocking control.
const channel = (r: Row) => {
  if (r.decision === "auto_approved") return "Risk policy";
  if (r.decision === "blocked") return "Blocked by a control";
  if (r.decision === "pending" || !r.decided) return "—";
  return r.decided_via || "email";
};

const SIGN_IN_TIP = "Sign in to approve";
const BLUE_BUTTON = "text-sm font-medium text-white bg-gradient-to-r from-indigo-500 to-purple-600 hover:from-indigo-400 hover:to-purple-500 rounded-lg px-4 py-2 shadow-sm";
const message = (e: unknown, fallback: string) => (e instanceof Error && e.message) || fallback;

// Approval history: every Action Agent action, the SQL, who asked for it, who (or what) approved,
// rejected or blocked it and when, and whether it ran. LOW-risk actions are approved by the risk
// policy ("auto (LOW)"). Read from the dbops-approval-requests table, which keeps each record.
// Pending requests can be decided here by a signed-in SRE (DBA), whose username is recorded.
export default function ApprovalAudit() {
  const [rows, setRows] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [decideError, setDecideError] = useState<string | null>(null);
  const [generated, setGenerated] = useState<{ id: string; minutes: number } | null>(null);
  const [genError, setGenError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  // The signed-in SRE (DBA). null: signed out. sreOff: SRE sign-in is not configured on this host.
  const [operator, setOperator] = useState<Operator | null>(null);
  const [sreOff, setSreOff] = useState<string | null>(null);
  const [checked, setChecked] = useState(false);  // sign-in state known: avoids a flash of the sign-in button
  const [signInError, setSignInError] = useState<string | null>(null);
  const [signingIn, setSigningIn] = useState(false);

  const checkOperator = async () => {
    try {
      const r = await fetch(`${API_BASE}/api/sre/me`, { headers: consoleHeaders(), credentials: "same-origin" });
      const d = await r.json().catch(() => ({}));
      if (r.status === 503) { setSreOff(d?.detail || "SRE sign-in is not configured"); setOperator(null); return; }
      setSreOff(null);
      setOperator(r.ok ? { username: d.username, name: d.name || d.username } : null);
    } catch {
      setOperator(null);
    } finally {
      setChecked(true);
    }
  };

  // body is {demo: "alice"}: the demo DBA that setup created.
  // The session is kept in HttpOnly cookies, so a reload stays signed in.
  const signIn = async (body: Record<string, string>) => {
    setSigningIn(true); setSignInError(null);
    try {
      const r = await fetch(`${API_BASE}/api/sre/sign-in`, {
        method: "POST", headers: consoleHeaders(), credentials: "same-origin", body: JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) { setSignInError(d?.detail || "Sign-in failed"); if (r.status === 503) setSreOff(d?.detail); return; }
      setOperator({ username: d.username, name: d.name || d.username });
    } catch {
      setSignInError("Backend not connected");
    } finally {
      setSigningIn(false);
    }
  };

  const signOut = async () => {
    try { await fetch(`${API_BASE}/api/sre/sign-out`, { method: "POST", headers: consoleHeaders(), credentials: "same-origin" }); } catch {}
    setOperator(null);
  };

  // A 401 from an SRE route means the sign-in expired: show the sign-in button again.
  const sreFetch = async (path: string) => {
    const res = await fetch(`${API_BASE}/api/sre/${path}`, { method: "POST", headers: consoleHeaders(), credentials: "same-origin" });
    const d = await res.json().catch(() => ({}));
    if (res.status === 401) setOperator(null);
    if (res.status === 503) setSreOff(d?.detail || "SRE sign-in is not configured");
    if (!res.ok) throw new Error(d?.detail || `HTTP ${res.status}`);
    return d;
  };

  const decide = async (r: Row, decision: "approve" | "reject") => {
    if (!operator) { setDecideError(SIGN_IN_TIP); return; }
    const verb = decision === "approve" ? "Approve" : "Reject";
    if (!window.confirm(`${verb} ${r.request_id} as ${operator.username}?\n\n${r.action}${r.risk ? " (" + r.risk + ")" : ""}\n\n${r.sql || "(no SQL)"}`)) return;
    setBusy(r.request_id); setDecideError(null);
    try {
      const d = await sreFetch(`approvals/${encodeURIComponent(r.request_id)}/${decision}`);
      setRows((rs) => rs.map((x) => x.request_id === r.request_id
        ? { ...x, decision: d.status, decided_via: "SRE dashboard", decided_by: d.decided_by, approved_by: d.approved_by, approval_id: d.approval_id } : x));
    } catch (e: unknown) {
      setDecideError(message(e, "could not record the decision"));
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
    } catch (e: unknown) {
      setGenError(message(e, "could not generate an approval ID"));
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
      } catch (e: unknown) {
        if (active) setError(message(e, "fetch failed"));
      }
    };
    ensureConsoleSession(API_BASE).finally(() => { load(); checkOperator(); });
    const t = setInterval(load, 5000);
    return () => { active = false; clearInterval(t); };
  }, []);

  return (
    <div className="rounded-2xl bg-slate-950 p-3 text-slate-100">
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
        <div>
          <h3 className="text-sm font-semibold text-white">Approval history</h3>
          <p className="text-xs text-slate-400">
            {operator ? `${rows.length} ${rows.length === 1 ? "request" : "requests"} · every change an agent asked for, and who decided` : "Every change an agent asked for, and who decided"}
          </p>
        </div>
        <span className="flex items-center gap-3 text-sm">
          {sreOff ? (
            <span className="text-xs text-amber-300" title="Set SRE_USER_POOL_ID and SRE_USER_POOL_CLIENT_ID on the backend">{sreOff}</span>
          ) : !checked ? (
            <span className="text-xs text-slate-400">Checking sign-in...</span>
          ) : operator ? (
            <span className="flex items-center gap-2 rounded-full border border-emerald-400/50 bg-emerald-600/20 px-3 py-1 text-sm text-slate-100">
              <span className="h-2 w-2 rounded-full bg-emerald-400" />
              Signed in as <span className="font-medium text-white">{operator.name}</span>
              <span className="text-slate-500">|</span>
              <button onClick={signOut} className="text-indigo-200 hover:text-white">Sign out</button>
            </span>
          ) : (
            <span className="flex items-center gap-2">
              <button type="button" disabled={signingIn} onClick={() => signIn({ demo: "alice" })}
                      className={`${BLUE_BUTTON} disabled:opacity-50`}>
                {signingIn ? "Signing in..." : "Sign in as DBA to Approval Portal"}
              </button>
              {signInError && <span className="text-xs text-orange-300" role="alert">{signInError}</span>}
            </span>
          )}
        </span>
      </div>
      {operator && error && <p className="text-sm text-slate-300 mb-2">{error}</p>}
      {operator && (<>
      <div className="flex flex-wrap items-center gap-3 mb-3 rounded-lg border border-slate-800 bg-slate-950/70 p-3">
        <button onClick={generate} className={BLUE_BUTTON}>
          Generate approval ID
        </button>
        {generated && (
          <>
            <span className="font-mono text-sm text-white">{generated.id}</span>
            <button onClick={copy} className="text-xs text-indigo-200 border border-indigo-400/40 rounded-md px-2 py-1 hover:bg-indigo-500/15">
              {copied ? "Copied" : "Copy"}
            </button>
            <span className="text-xs text-slate-300">Paste it on the approval page. Valid for {generated.minutes} minutes, for one request.</span>
          </>
        )}
        {!generated && !genError && <span className="text-xs text-slate-300">Approve or reject a pending request below, or paste this ID on the approval page from the email.</span>}
        {genError && <span className="text-xs text-orange-300">{genError}</span>}
      </div>
      {decideError && <p className="text-sm text-orange-300 mb-2">{decideError}</p>}
      {!error && rows.length === 0 && (
        <p className="rounded-lg border border-dashed border-slate-700 px-3 py-4 text-center text-sm text-slate-400">No approval requests yet.</p>
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-slate-800">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-slate-400 bg-slate-950/70 border-b border-slate-800 [&>th]:font-medium [&>th:first-child]:pl-3">
                <th className="py-2 pr-3">Request</th>
                <th className="py-2 pr-3">Approval ID</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">By</th>
                <th className="py-2 pr-3">Change</th>
                <th className="py-2 pr-3">Decision</th>
                <th className="py-2 pr-3">Approved by</th>
                <th className="py-2 pr-3">Approved via</th>
                <th className="py-2 pr-3">Approved at</th>
                <th className="py-2 pr-3">Ran</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800">
              {rows.map((r) => (
                <Fragment key={r.request_id}>
                  <tr className="align-top cursor-pointer hover:bg-slate-800/50 [&>td:first-child]:pl-3"
                      onClick={() => setOpen(open === r.request_id ? null : r.request_id)} title="Show the SQL">
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300">{r.request_id}</td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300 whitespace-nowrap">{approvalId(r)}</td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300">{r.requested}</td>
                    <td className="py-2.5 pr-3 text-slate-200" title={[r.requested_identity, r.request_prompt].filter(Boolean).join("\n")}>
                      {r.requested_by || "Action Agent"}
                    </td>
                    <td className="py-2.5 pr-3">
                      <span className="text-white">{r.action}</span>
                      {r.risk && <span className={`ml-2 rounded-full px-2.5 py-0.5 text-xs font-medium ${RISK[r.risk.toUpperCase()] || "text-slate-200 bg-slate-700 ring-1 ring-slate-600"}`}>{r.risk}</span>}
                    </td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">
                      <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${DECISION[r.decision] || "text-slate-300 bg-slate-800 ring-1 ring-slate-700"}`}>{r.decision}</span>
                      {r.decision === "pending" && (
                        <span className="ml-2 inline-flex gap-1" onClick={(e) => e.stopPropagation()}>
                          <button disabled={busy === r.request_id || !operator} onClick={() => decide(r, "approve")}
                                  title={operator ? undefined : SIGN_IN_TIP}
                                  className="text-xs text-white bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 rounded-md px-2.5 py-0.5">
                            Approve
                          </button>
                          <button disabled={busy === r.request_id || !operator} onClick={() => decide(r, "reject")}
                                  title={operator ? undefined : SIGN_IN_TIP}
                                  className="text-xs text-orange-200 border border-orange-400/50 hover:bg-orange-500/15 disabled:opacity-50 rounded-md px-2.5 py-0.5">
                            Reject
                          </button>
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 pr-3 text-slate-200">{approver(r)}</td>
                    <td className="py-2.5 pr-3 text-xs text-slate-300 whitespace-nowrap">{channel(r)}</td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300">{r.decided || "—"}</td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-slate-300">
                      {r.ran ? <>{r.ran} {r.result === "success" ? <span className="text-emerald-400">✓</span> : r.result ? <span className="text-orange-300">✗</span> : null}</> : "—"}
                    </td>
                  </tr>
                  {open === r.request_id && (
                    <tr className="bg-slate-950/60">
                      <td colSpan={10} className="px-3 py-3 space-y-1.5">
                        {r.reason && <p className="text-xs text-slate-200">{r.reason}</p>}
                        {r.request_prompt && <p className="text-xs text-slate-300"><span className="text-slate-400">Prompt:</span> {r.request_prompt}</p>}
                        {r.requested_identity && <p className="text-xs text-slate-400">Requested by {r.requested_by} · {r.requested_identity}</p>}
                        <pre className="font-mono text-xs text-slate-100 bg-slate-900 border border-slate-700 rounded-lg p-3 whitespace-pre-wrap">{r.sql || "(no SQL)"}</pre>
                        {r.result && r.result !== "success" && <p className="text-xs text-orange-300">{r.result}</p>}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
      </>)}
      </div>
    </div>
  );
}
