"""Google OAuth + Calendar REST over httpx, acting as the signed-in user."""
import os
import time
from datetime import datetime
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet

SCOPES = "openid email profile https://www.googleapis.com/auth/calendar.events"
CAL_SCOPE = "https://www.googleapis.com/auth/calendar.events"
TOKEN_URL = "https://oauth2.googleapis.com/token"

_http = httpx.Client(timeout=15)
_access: dict[str, tuple[str, float]] = {}  # email -> (access token, expiry epoch); per warm instance


class GoogleAuthExpired(Exception):
    """Refresh token revoked/expired (Testing-mode apps: 7 days). User must sign in again."""


def _fernet() -> Fernet:
    return Fernet(os.environ["TOKEN_ENC_KEY"])


def encrypt(s: str) -> str:
    return _fernet().encrypt(s.encode()).decode()


def decrypt(s: str) -> str:
    return _fernet().decrypt(s.encode()).decode()


# ---- OAuth -------------------------------------------------------------------

def auth_url(redirect_uri: str, state: str) -> str:
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "consent",  # always return a refresh token
        "include_granted_scopes": "true",
        "state": state,
    })


def exchange_code(code: str, redirect_uri: str) -> dict:
    r = _http.post(TOKEN_URL, data={
        "code": code,
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    })
    r.raise_for_status()
    return r.json()


def userinfo(access_token: str) -> dict:
    r = _http.get("https://openidconnect.googleapis.com/v1/userinfo", headers={"Authorization": f"Bearer {access_token}"})
    r.raise_for_status()
    return r.json()


def access_token(user: dict) -> str:
    cached = _access.get(user["email"])
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    if not user.get("refresh_token_enc"):
        raise GoogleAuthExpired("No Google token on file, sign in again.")
    r = _http.post(TOKEN_URL, data={
        "client_id": os.environ["GOOGLE_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
        "refresh_token": decrypt(user["refresh_token_enc"]),
        "grant_type": "refresh_token",
    })
    if r.status_code in (400, 401) and r.json().get("error") in ("invalid_grant", "unauthorized_client"):
        _access.pop(user["email"], None)
        raise GoogleAuthExpired("Google access expired or was revoked, sign in again.")
    r.raise_for_status()
    j = r.json()
    _access[user["email"]] = (j["access_token"], time.time() + j.get("expires_in", 3600))
    return j["access_token"]


# ---- Calendar ----------------------------------------------------------------

def _cal(user: dict, method: str, path: str = "", headers: dict | None = None, **kw) -> dict | None:
    url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(os.environ['SHARED_CALENDAR_ID'], safe='')}/events{path}"
    for attempt in (1, 2):
        r = _http.request(method, url, headers={"Authorization": f"Bearer {access_token(user)}", **(headers or {})}, **kw)
        if r.status_code == 401 and attempt == 1:
            _access.pop(user["email"], None)  # stale cached token: refresh once and retry
            continue
        r.raise_for_status()
        return r.json() if r.content else None


def list_events(user: dict, time_min: datetime, time_max: datetime) -> list[dict]:
    items, page = [], None
    while True:
        params = {
            "timeMin": time_min.isoformat(), "timeMax": time_max.isoformat(),
            "singleEvents": "true", "orderBy": "startTime", "maxResults": 250,
        }
        if page:
            params["pageToken"] = page
        j = _cal(user, "GET", params=params)
        items += j.get("items", [])
        page = j.get("nextPageToken")
        if not page:
            return items


def get_event(user: dict, event_id: str) -> dict:
    return _cal(user, "GET", f"/{quote(event_id, safe='')}")


def insert_event(user: dict, body: dict) -> dict:
    return _cal(user, "POST", json=body)


def patch_event(user: dict, event_id: str, body: dict, etag: str | None = None) -> dict:
    """With `etag`, Google answers 412 if someone changed the event since we read it."""
    return _cal(user, "PATCH", f"/{quote(event_id, safe='')}", headers={"If-Match": etag} if etag else None, json=body)


def delete_event(user: dict, event_id: str) -> None:
    _cal(user, "DELETE", f"/{quote(event_id, safe='')}")
