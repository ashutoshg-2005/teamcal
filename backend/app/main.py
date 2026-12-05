import os
import secrets
from datetime import datetime

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Route

from . import db, google, service
from .mcp_server import mcp_app

FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000").rstrip("/")
REDIRECT_URI = f"{FRONTEND_URL}/api/auth/callback"  # browser only ever sees the frontend origin (Next.js rewrite)

app = FastAPI(title="Shared Calendar API")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SESSION_SECRET"],
    https_only=FRONTEND_URL.startswith("https"),
    same_site="lax",
    max_age=30 * 24 * 3600,
)
app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))


# ---- errors ------------------------------------------------------------------

@app.exception_handler(service.ConflictError)
def _conflict(_: Request, ex: service.ConflictError):
    return JSONResponse({"detail": ex.payload["message"], **ex.payload}, status_code=409)


@app.exception_handler(google.GoogleAuthExpired)
def _expired(_: Request, ex: google.GoogleAuthExpired):
    return JSONResponse({"detail": str(ex), "reauth": True}, status_code=401)


@app.exception_handler(httpx.HTTPStatusError)
def _google_error(_: Request, ex: httpx.HTTPStatusError):
    code = ex.response.status_code
    detail = {404: "Event not found.", 410: "Event was already deleted.", 403: "Google denied access to the shared calendar.",
              412: "Someone else changed this event just now. Refresh and try again."}
    return JSONResponse({"detail": detail.get(code, f"Google Calendar error {code}.")}, status_code=code if code in detail else 502)


@app.exception_handler(ValueError)
def _bad_value(_: Request, ex: ValueError):
    return JSONResponse({"detail": str(ex)}, status_code=422)


@app.exception_handler(TimeoutError)
def _busy(_: Request, ex: TimeoutError):
    return JSONResponse({"detail": str(ex)}, status_code=503)


# ---- auth --------------------------------------------------------------------

def current_user(request: Request) -> dict:
    email = request.session.get("email")
    user = email and db.get_user(email)
    if not user:
        raise HTTPException(401, "Not signed in")
    return user


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/auth/login")
def login(request: Request):
    state = secrets.token_urlsafe(24)
    request.session["oauth_state"] = state
    return RedirectResponse(google.auth_url(REDIRECT_URI, state))


@app.get("/auth/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    expected = request.session.pop("oauth_state", None)
    if error or not code or not state or not secrets.compare_digest(state, expected or ""):
        return RedirectResponse(f"{FRONTEND_URL}/?error={error or 'state_mismatch'}")
    tokens = google.exchange_code(code, REDIRECT_URI)
    if google.CAL_SCOPE not in tokens.get("scope", "").split():
        # Google's consent screen lets users untick individual scopes.
        return RedirectResponse(f"{FRONTEND_URL}/?error=calendar_permission_required")
    info = google.userinfo(tokens["access_token"])
    refresh = tokens.get("refresh_token")
    db.upsert_user(info["email"], info.get("name") or info["email"], info.get("picture"),
                   google.encrypt(refresh) if refresh else None)
    request.session["email"] = info["email"]
    return RedirectResponse(f"{FRONTEND_URL}/")


@app.post("/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/me")
def me(user: dict = Depends(current_user)):
    return {"email": user["email"], "name": user["name"], "color": user.get("color"),
            "picture": user.get("picture"), "has_api_key": bool(user.get("api_key_hash")),
            "calendar_id": os.environ["SHARED_CALENDAR_ID"]}


@app.post("/me/api-key")
def api_key(user: dict = Depends(current_user)):
    return {"api_key": db.new_api_key(user["email"])}


@app.get("/users")
def users(_: dict = Depends(current_user)):
    return [{"email": e, "name": p.get("name"), "color": p.get("color")} for e, p in db.people().items()]


# ---- events ------------------------------------------------------------------

class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    start: str
    end: str
    timezone: str = service.DEFAULT_TZ
    description: str = Field(default="", max_length=4000)


class EventPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start: str | None = None
    end: str | None = None
    timezone: str | None = None
    description: str | None = Field(default=None, max_length=4000)


@app.get("/events")
def get_events(start: datetime, end: datetime, user: dict = Depends(current_user)):
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("start and end must include a UTC offset")
    return [service.public(e) for e in service.list_events(user, start, end)]


@app.post("/events", status_code=201)
def create(body: EventIn, user: dict = Depends(current_user)):
    return service.public(service.create_event(user, body.title, body.start, body.end, body.timezone, body.description))


@app.patch("/events/{event_id}")
def update(event_id: str, body: EventPatch, user: dict = Depends(current_user)):
    return service.public(service.update_event(user, event_id, body.title, body.start, body.end,
                                               body.timezone, body.description))


@app.delete("/events/{event_id}", status_code=204)
def delete(event_id: str, user: dict = Depends(current_user)):
    service.delete_event(user, event_id)
