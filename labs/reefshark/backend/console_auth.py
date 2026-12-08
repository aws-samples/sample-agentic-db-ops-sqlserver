"""Gate for console routes that change state (start or stop load, ship releases).

The console is served through the workshop's CloudFront distribution, so these
routes are reachable from the internet. They require the participant's Code
Editor token, the same credential that already gates Code Editor (the `tkn`
value in the workshop's Code Editor URL). It is read from the token file Code
Editor uses, so no new secret is created.

The browser sends it as the X-Console-Token header (the console stores the
`tkn` query parameter from its URL). Fails closed: if the token file is missing
or empty, every gated request is rejected.
"""
import hmac
import os

from fastapi import Header, HTTPException

TOKEN_FILE = os.getenv(
    "CONSOLE_TOKEN_FILE", "/home/participant/.code-editor-server/data/token")


def _expected():
    try:
        with open(TOKEN_FILE) as f:
            return f.read().strip()
    except OSError:
        return ""


def require_console_token(x_console_token: str = Header(default="")):
    expected = _expected()
    if not expected:
        raise HTTPException(status_code=503, detail="Console token is not configured on this host")
    if not x_console_token or not hmac.compare_digest(x_console_token, expected):
        raise HTTPException(status_code=401, detail="Open the console from the workshop link (missing or wrong token)")
    return True
