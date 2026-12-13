"""Traveler sign-in for the Atlas chat, with Amazon Cognito.

The console token (console_auth.py) says this browser may use the workshop's Atlas site.
Traveler sign-in says WHICH traveler is chatting, so each one has their own Kai conversation
memory, answer audit rows and "Delete my data".

- Sign-in: Cognito USER_PASSWORD_AUTH against the Atlas traveler pool (ATLAS_USER_POOL_ID,
  ATLAS_USER_POOL_CLIENT_ID, set by the Code Editor stack). Setup creates two demo travelers,
  bob and alice, with generated passwords kept in the atlas-demo-travelers secret.
- Session: the access and refresh tokens live in HttpOnly, Secure, SameSite=Strict cookies on
  /app. The page never sees them.
- Verification: every request sends the access token to Cognito GetUser, so Cognito checks it
  (signature, expiry, sign-out). Results are cached for a minute per token. An expired access
  token is refreshed with the refresh token.
- Fails closed: without the pool settings, or without a valid session, traveler routes
  return 503 or 401. There is no anonymous traveler.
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

log = logging.getLogger("traveler_auth")

REGION = os.getenv("AWS_REGION", "us-west-2")
POOL_ID = os.getenv("ATLAS_USER_POOL_ID", "")
CLIENT_ID = os.getenv("ATLAS_USER_POOL_CLIENT_ID", "")
DEMO_SECRET = os.getenv("ATLAS_DEMO_TRAVELERS_SECRET", "atlas-demo-travelers")
ACCESS_COOKIE, REFRESH_COOKIE = "atlas-traveler-at", "atlas-traveler-rt"
USERNAME = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
TRAVELER_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")  # a Cognito sub

_cognito = None
_cache, _lock = {}, threading.Lock()


def _client():
    global _cognito
    if not POOL_ID or not CLIENT_ID:
        raise HTTPException(status_code=503, detail="Traveler sign-in is not configured on this host")
    _cognito = _cognito or boto3.client("cognito-idp", region_name=REGION)
    return _cognito


def _set_session(resp: Response, tokens: dict):
    resp.set_cookie(ACCESS_COOKIE, tokens["AccessToken"], max_age=int(tokens.get("ExpiresIn", 3600)),
                    path="/app", httponly=True, secure=True, samesite="strict")
    if tokens.get("RefreshToken"):
        resp.set_cookie(REFRESH_COOKIE, tokens["RefreshToken"], max_age=24 * 3600,
                        path="/app", httponly=True, secure=True, samesite="strict")


def clear_session(resp: Response):
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        resp.delete_cookie(name, path="/app", secure=True, httponly=True, samesite="strict")


def sign_in(resp: Response, username: str, password: str) -> dict:
    if not USERNAME.match(username or "") or not password or len(password) > 256:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    try:
        r = _client().initiate_auth(ClientId=CLIENT_ID, AuthFlow="USER_PASSWORD_AUTH",
                                    AuthParameters={"USERNAME": username, "PASSWORD": password})
    except _client().exceptions.NotAuthorizedException:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    except _client().exceptions.UserNotFoundException:
        raise HTTPException(status_code=401, detail="Wrong username or password")
    if "AuthenticationResult" not in r:  # a challenge, such as a new password: not used for travelers
        raise HTTPException(status_code=401, detail="This account needs attention in Amazon Cognito")
    tokens = r["AuthenticationResult"]
    _set_session(resp, tokens)
    return _lookup(tokens["AccessToken"])


def demo_sign_in(resp: Response, who: str) -> dict:
    """Sign in as one of the demo travelers that setup created, with its password from Secrets Manager."""
    if who not in ("bob", "alice"):
        raise HTTPException(status_code=404, detail="No such demo traveler")
    _client()
    try:
        secret = json.loads(boto3.client("secretsmanager", region_name=REGION)
                            .get_secret_value(SecretId=DEMO_SECRET)["SecretString"])
    except Exception as e:
        log.warning("demo travelers unavailable: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="The demo travelers are not set up on this host")
    return sign_in(resp, who, secret.get(who, ""))


def _lookup(access_token: str) -> dict:
    """Ask Cognito who this access token belongs to. Raises 401 if Cognito rejects it."""
    key = hashlib.sha256(access_token.encode()).hexdigest()
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and hit["until"] > now:
            return hit["who"]
    try:
        u = _client().get_user(AccessToken=access_token)
    except _client().exceptions.NotAuthorizedException:
        raise HTTPException(status_code=401, detail="Your sign-in has expired")
    attrs = {a["Name"]: a["Value"] for a in u.get("UserAttributes", [])}
    sub = attrs.get("sub", "")
    if not TRAVELER_ID.match(sub):
        raise HTTPException(status_code=401, detail="Your sign-in has expired")
    who = {"traveler_id": sub, "username": u.get("Username", "")}
    with _lock:
        if len(_cache) > 2000:
            _cache.clear()
        _cache[key] = {"who": who, "until": now + 60}
    return who


def require_traveler(response: Response,
                     access: str = Cookie(default="", alias=ACCESS_COOKIE),
                     refresh: str = Cookie(default="", alias=REFRESH_COOKIE)) -> dict:
    """FastAPI dependency: the signed-in traveler, or 401. Refreshes an expired access token."""
    _client()
    if access:
        try:
            return _lookup(access)
        except HTTPException:
            pass
    if refresh:
        try:
            r = _client().initiate_auth(ClientId=CLIENT_ID, AuthFlow="REFRESH_TOKEN_AUTH",
                                        AuthParameters={"REFRESH_TOKEN": refresh})
            tokens = r["AuthenticationResult"]
            _set_session(response, tokens)
            return _lookup(tokens["AccessToken"])
        except Exception:
            pass
    raise HTTPException(status_code=401, detail="Sign in as a traveler to chat with Kai")


def sign_out(resp: Response, access: str):
    if access:
        try:
            _client().global_sign_out(AccessToken=access)  # revokes the refresh token too
        except Exception:
            pass
        with _lock:
            _cache.pop(hashlib.sha256(access.encode()).hexdigest(), None)
    clear_session(resp)
