"""SRE (DBA) sign-in for the SRE dashboard, with Amazon Cognito.

The console token (console_auth.py) says this browser may view the SRE dashboard. SRE sign-in
says WHICH operator approves or rejects a change, so Approval history records a person
(decided_by) and not only "SRE dashboard". Same design as traveler_auth.py, on its own pool:

- Sign-in: Cognito USER_PASSWORD_AUTH against the SRE operator pool (SRE_USER_POOL_ID,
  SRE_USER_POOL_CLIENT_ID, set by the Code Editor stack). Setup creates the demo operator alice
  ("Alice (DBA)") with the password the stack generated (SREPassword in the Event outputs), kept
  in the sre-demo-operators secret. "Sign in as Alice (DBA)" reads it there, like "Sign in as Bob".
- Session: the access and refresh tokens live in HttpOnly, Secure, SameSite=Strict cookies with
  their own names on /app/api/sre, so they never mix with a traveler session.
- Verification: every request sends the access token to Cognito GetUser, so Cognito checks it
  (signature, expiry, sign-out). Results are cached for a minute per token. An expired access
  token is refreshed with the refresh token.
- Fails closed: without the pool settings, SRE routes return 503 "SRE sign-in is not
  configured"; without a valid session, 401. Nothing is approved anonymously.
- Authorization: every user in this pool is an operator allowed to approve. Self sign-up is off,
  so only an administrator can add one.
"""
import hashlib
import json
import logging
import os
import re
import threading
import time

import boto3
from fastapi import Cookie, HTTPException, Response

log = logging.getLogger("sre_auth")

REGION = os.getenv("AWS_REGION", "us-west-2")
POOL_ID = os.getenv("SRE_USER_POOL_ID", "")
CLIENT_ID = os.getenv("SRE_USER_POOL_CLIENT_ID", "")
ACCESS_COOKIE, REFRESH_COOKIE = "atlas-sre-at", "atlas-sre-rt"
COOKIE_PATH = "/app/api/sre"
DEMO_SECRET = os.getenv("SRE_DEMO_OPERATORS_SECRET", "sre-demo-operators")
DEMO_OPERATORS = {"alice"}
_demo_passwords = {}
USERNAME = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
SUB = re.compile(r"^[A-Za-z0-9-]{1,64}$")

_cognito = None
_cache, _lock = {}, threading.Lock()


def configured() -> bool:
    return bool(POOL_ID and CLIENT_ID)


def _client():
    global _cognito
    if not configured():
        raise HTTPException(status_code=503, detail="SRE sign-in is not configured")
    _cognito = _cognito or boto3.client("cognito-idp", region_name=REGION)
    return _cognito


def _set_session(resp: Response, tokens: dict):
    resp.set_cookie(ACCESS_COOKIE, tokens["AccessToken"], max_age=int(tokens.get("ExpiresIn", 3600)),
                    path=COOKIE_PATH, httponly=True, secure=True, samesite="strict")
    if tokens.get("RefreshToken"):
        resp.set_cookie(REFRESH_COOKIE, tokens["RefreshToken"], max_age=12 * 3600,
                        path=COOKIE_PATH, httponly=True, secure=True, samesite="strict")


def clear_session(resp: Response):
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        resp.delete_cookie(name, path=COOKIE_PATH, secure=True, httponly=True, samesite="strict")


def sign_in(resp: Response, username: str, password: str) -> dict:
    if not USERNAME.match(username or "") or not password or len(password) > 256:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    client = _client()
    try:
        r = client.initiate_auth(ClientId=CLIENT_ID, AuthFlow="USER_PASSWORD_AUTH",
                                 AuthParameters={"USERNAME": username, "PASSWORD": password})
    except (client.exceptions.NotAuthorizedException, client.exceptions.UserNotFoundException):
        raise HTTPException(status_code=401, detail="Wrong username or password")
    if "AuthenticationResult" not in r:  # a challenge, such as a new password
        raise HTTPException(status_code=401, detail="This account needs attention in Amazon Cognito")
    tokens = r["AuthenticationResult"]
    _set_session(resp, tokens)
    return _lookup(tokens["AccessToken"])


def demo_sign_in(resp: Response, who: str) -> dict:
    """Sign in as the demo DBA that setup created, with its password from Secrets Manager (cached)."""
    if who not in DEMO_OPERATORS:
        raise HTTPException(status_code=404, detail="No such demo DBA")
    _client()
    with _lock:
        password = _demo_passwords.get(who)
    if not password:
        try:
            secret = json.loads(boto3.client("secretsmanager", region_name=REGION)
                                .get_secret_value(SecretId=DEMO_SECRET)["SecretString"])
        except Exception as e:
            log.warning("demo DBA unavailable: %s", type(e).__name__)
            raise HTTPException(status_code=503, detail="The demo DBA is not set up on this host")
        password = secret.get(who, "")
        with _lock:
            _demo_passwords[who] = password
    try:
        return sign_in(resp, who, password)
    except HTTPException:
        with _lock:
            _demo_passwords.pop(who, None)  # the password may have changed: read it again next time
        raise


def _lookup(access_token: str) -> dict:
    """Ask Cognito who this access token belongs to. Raises 401 if Cognito rejects it."""
    key = hashlib.sha256(access_token.encode()).hexdigest()
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and hit["until"] > now:
            return hit["who"]
    client = _client()
    try:
        u = client.get_user(AccessToken=access_token)
    except client.exceptions.NotAuthorizedException:
        raise HTTPException(status_code=401, detail="Your SRE sign-in has expired")
    attrs = {a["Name"]: a["Value"] for a in u.get("UserAttributes", [])}
    sub = attrs.get("sub", "")
    if not SUB.match(sub):
        raise HTTPException(status_code=401, detail="Your SRE sign-in has expired")
    username = u.get("Username", "")
    who = {"sub": sub, "username": username, "name": attrs.get("name") or username}
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = {"who": who, "until": now + 60}
    return who


def require_sre(response: Response,
                access: str = Cookie(default="", alias=ACCESS_COOKIE),
                refresh: str = Cookie(default="", alias=REFRESH_COOKIE)) -> dict:
    """FastAPI dependency: the signed-in operator, or 401 (503 when sign-in is not configured)."""
    client = _client()
    if access:
        try:
            return _lookup(access)
        except HTTPException:
            pass
    if refresh:
        try:
            r = client.initiate_auth(ClientId=CLIENT_ID, AuthFlow="REFRESH_TOKEN_AUTH",
                                     AuthParameters={"REFRESH_TOKEN": refresh})
            tokens = r["AuthenticationResult"]
            _set_session(response, tokens)
            return _lookup(tokens["AccessToken"])
        except Exception:
            pass
    raise HTTPException(status_code=401, detail="Sign in to approve")


def sign_out(resp: Response, access: str):
    if access and configured():
        try:
            _client().global_sign_out(AccessToken=access)  # revokes the refresh token too
        except Exception:
            pass
        with _lock:
            _cache.pop(hashlib.sha256(access.encode()).hexdigest(), None)
    clear_session(resp)
