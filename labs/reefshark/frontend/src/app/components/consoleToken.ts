// The console's state-changing routes require the participant's Code Editor
// token. The workshop link passes it as ?tkn=...; keep it for this browser tab
// and send it as the X-Console-Token header.
const KEY = "reefshark-console-token";

export function consoleToken(): string {
  if (typeof window === "undefined") return "";
  const fromUrl = new URLSearchParams(window.location.search).get("tkn");
  if (fromUrl) {
    sessionStorage.setItem(KEY, fromUrl);
    return fromUrl;
  }
  return sessionStorage.getItem(KEY) || "";
}

export function consoleHeaders(): Record<string, string> {
  return { "Content-Type": "application/json", "X-Console-Token": consoleToken() };
}

// If the page was opened with ?tkn=, trade it for an HttpOnly session cookie so
// other tabs and later visits are authorized too. Returns whether this browser
// is authorized for the console buttons.
export async function ensureConsoleSession(apiBase: string): Promise<boolean> {
  const tkn = consoleToken();
  try {
    if (tkn) {
      const r = await fetch(`${apiBase}/api/console/session`, {
        method: "POST", headers: { "X-Console-Token": tkn }, credentials: "same-origin",
      });
      if (r.ok) return true;
    }
    const s = await fetch(`${apiBase}/api/console/session`, { credentials: "same-origin" });
    const j = await s.json();
    return !!j.authorized;
  } catch {
    return !!tkn;
  }
}
