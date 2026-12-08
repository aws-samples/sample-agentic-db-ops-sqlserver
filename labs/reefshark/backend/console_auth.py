"""Gate for console routes that change state (start or stop load, ship releases).

The console is served through the workshop's CloudFront distribution, so these
routes are reachable from the internet. They require the participant's Code
Editor token, the same credential that already gates Code Editor (the `tkn`
value in the workshop's Code Editor URL). It is read from the token file Code
Editor uses, so no new secret is created.

Accepted from either:
- the X-Console-Token header (the console stores the `tkn` query parameter from
  its URL), or
- the `vscode-tkn` cookie that Code Editor sets on the same CloudFront domain
  after the participant opens Code Editor with its URL.
Both are compared against the same token file. Fails closed: if the token file
is missing or empty, every gated request is rejected.
"""
import hmac
import logging
import os

from fastapi import Cookie, Header, HTTPException

log = logging.getLogger("console_auth")

TOKEN_FILE = os.getenv(
    "CONSOLE_TOKEN_FILE", "/home/participant/.code-editor-server/data/token")


def _expected():
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def require_console_token(x_console_token: str = Header(default=""),
                          vscode_tkn: str = Cookie(default="", alias="vscode-tkn")):
    expected = _expected()
    if not expected:
        raise HTTPException(status_code=503, detail="Console token is not configured on this host")
    supplied = [t for t in (x_console_token, vscode_tkn) if t]
    if not any(hmac.compare_digest(t, expected) for t in supplied):
        # Log which credentials arrived (never their values) to diagnose 401s.
        log.warning("console auth rejected: header=%s cookie=%s",
                    "absent" if not x_console_token else "mismatch",
                    "absent" if not vscode_tkn else "mismatch")
        raise HTTPException(status_code=401, detail="Not authorized: open Code Editor from the workshop URL first, or add ?tkn=<Code Editor token> to this page's URL")
    return True
