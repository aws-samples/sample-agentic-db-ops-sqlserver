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
