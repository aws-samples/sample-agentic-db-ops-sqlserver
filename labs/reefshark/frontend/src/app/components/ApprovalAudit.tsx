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
  approved: "text-emerald-700 bg-emerald-50", rejected: "text-red-700 bg-red-50",
  pending: "text-amber-700 bg-amber-50", expired: "text-slate-600 bg-slate-100",
  auto_approved: "text-emerald-700 bg-emerald-50", blocked: "text-red-700 bg-red-50",
  cancelled: "text-slate-600 bg-slate-100",
};

const SIGN_IN_TIP = "Sign in to approve";
const BLUE_BUTTON = "text-sm font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg px-4 py-2";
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
        ? { ...x, decision: d.status, decided_via: "SRE dashboard", decided_by: d.decided_by, approved_by: d.approved_by } : x));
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
    <div className="bg-white rounded-xl border border-slate-200 p-4">
      <div className="flex items-center mb-3 gap-3">
        {operator && (
          <span className="text-sm font-bold text-slate-600">
            Approval history<span className="font-normal text-slate-500"> · {rows.length} requests</span>
          </span>
        )}
        <span className="flex items-center gap-3 text-sm text-slate-500">
          {sreOff ? (
            <span className="text-xs text-amber-700" title="Set SRE_USER_POOL_ID and SRE_USER_POOL_CLIENT_ID on the backend">{sreOff}</span>
          ) : !checked ? (
            <span className="text-xs text-slate-400">Checking sign-in...</span>
          ) : operator ? (
            <span className="text-xs text-slate-600">
              Signed in as <span className="font-semibold">{operator.name}</span>
              {" · "}
              <button onClick={signOut} className="text-blue-700 hover:underline">Sign out</button>
            </span>
          ) : (
            <span className="flex items-center gap-2">
              <button type="button" disabled={signingIn} onClick={() => signIn({ demo: "alice" })}
                      className={`${BLUE_BUTTON} disabled:opacity-50`}>
                {signingIn ? "Signing in..." : "Sign in as DBA to Approval Portal"}
              </button>
              {signInError && <span className="text-xs text-red-600" role="alert">{signInError}</span>}
            </span>
          )}
        </span>
      </div>
      {operator && error && <p className="text-sm text-slate-500 mb-2">{error}</p>}
      {operator && (<>
      <div className="flex flex-wrap items-center gap-3 mb-3 bg-slate-50 border border-slate-200 rounded-lg p-3">
        <button onClick={generate} className={BLUE_BUTTON}>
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
      {decideError && <p className="text-sm text-red-600 mb-2">{decideError}</p>}
      {!error && rows.length === 0 && <p className="text-sm text-slate-500">No approval requests yet.</p>}
      {rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-slate-600 bg-slate-100 border-b border-slate-200 [&>th:first-child]:pl-3 [&>th:first-child]:rounded-l-md [&>th:last-child]:rounded-r-md">
                <th className="py-2 pr-3">Request</th>
                <th className="py-2 pr-3">Approval ID</th>
                <th className="py-2 pr-3">Requested</th>
                <th className="py-2 pr-3">By</th>
                <th className="py-2 pr-3">Change</th>
                <th className="py-2 pr-3">Decision</th>
                <th className="py-2 pr-3">Approved by</th>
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
                    <td className="py-2 pr-3 text-slate-600" title={[r.requested_identity, r.request_prompt].filter(Boolean).join("\n")}>
                      {r.requested_by || "Action Agent"}
                    </td>
                    <td className="py-2 pr-3 text-slate-700">
                      <span className="font-semibold">{r.action}</span>
                      {r.risk && <span className="ml-2 text-xs text-slate-500">{r.risk}</span>}
                    </td>
                    <td className="py-2 pr-3">
                      <span className={`text-xs font-bold rounded-full px-2 py-0.5 ${DECISION[r.decision] || "text-slate-600 bg-slate-100"}`}>{r.decision}</span>
                      {r.decision === "pending" && (
                        <span className="ml-2 inline-flex gap-1" onClick={(e) => e.stopPropagation()}>
                          <button disabled={busy === r.request_id || !operator} onClick={() => decide(r, "approve")}
                                  title={operator ? undefined : SIGN_IN_TIP}
                                  className="text-xs font-semibold text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 rounded px-2 py-0.5">
                            Approve
                          </button>
                          <button disabled={busy === r.request_id || !operator} onClick={() => decide(r, "reject")}
                                  title={operator ? undefined : SIGN_IN_TIP}
                                  className="text-xs font-semibold text-red-700 border border-red-300 hover:bg-red-50 disabled:opacity-50 rounded px-2 py-0.5">
                            Reject
                          </button>
                        </span>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-slate-600">{r.approved_by || "—"}</td>
                    <td className="py-2 pr-3 font-mono text-slate-600">{r.decided || "—"}</td>
                    <td className="py-2 pr-3 font-mono text-slate-600">
                      {r.ran ? `${r.ran} ${r.result === "success" ? "✓" : r.result ? "✗" : ""}` : "—"}
                    </td>
                  </tr>
                  {open === r.request_id && (
                    <tr className="border-b border-slate-100">
                      <td colSpan={9} className="py-2">
                        {r.reason && <p className="text-xs text-slate-600 mb-1">{r.reason}</p>}
                        {r.request_prompt && <p className="text-xs text-slate-600 mb-1">Prompt: {r.request_prompt}</p>}
                        {r.requested_identity && <p className="text-xs text-slate-500 mb-1">Requested by {r.requested_by} · {r.requested_identity}</p>}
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
      </>)}
    </div>
  );
}
