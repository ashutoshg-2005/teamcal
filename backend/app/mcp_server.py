"""Remote MCP server (Streamable HTTP, stateless JSON) for claude.ai / Claude Desktop.

Auth: a per-user API key, sent as `Authorization: Bearer <key>` (Claude Desktop via
mcp-remote) or as `?key=<key>` on the connector URL (claude.ai custom connectors
cannot send custom headers). The key maps to a Google-signed-in user, and every
calendar call is made with that user's own Google credentials.
"""
import contextvars
from datetime import datetime, timedelta
from urllib.parse import parse_qs

import anyio
import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse

from . import db, google, service

_user: contextvars.ContextVar[dict] = contextvars.ContextVar("mcp_user")

INSTRUCTIONS = """Shared team Google Calendar (two or more people book on it).
- Times are Asia/Kolkata (IST) unless the user names another zone. Pass wall-clock ISO times like 2026-12-05T15:00.
- Before editing or deleting, call list_events for that day to find the event id; never guess ids.
- If create_event/update_event returns status "conflict": tell the user who holds the slot and when (use the
  conflict label), offer the alternatives as a numbered list, and book the one they choose with another call.
- After any change, confirm what was booked/moved/cancelled with its time."""

mcp = MCPServer(name="shared-calendar", instructions=INSTRUCTIONS)


def _row(ev: dict, tz: str, me: str) -> dict:
    return {**service.brief(ev, tz), "mine": ev["owner_email"] == me, "description": ev["description"]}


async def _run(fn, *args, **kw) -> dict:
    """Run blocking service code off the event loop; turn expected failures into tool results."""
    user = _user.get()
    try:
        return await anyio.to_thread.run_sync(lambda: fn(user, *args, **kw))
    except service.ConflictError as c:
        return {"status": "conflict", **c.payload}
    except google.GoogleAuthExpired as ex:
        return {"status": "error", "message": f"{ex} Open the calendar website and sign in with Google again."}
    except httpx.HTTPStatusError as ex:
        code = ex.response.status_code
        msg = {404: "Event not found (it may have been deleted).", 410: "Event not found (it may have been deleted).",
               412: "Someone else changed this event just now. List the events again and retry."}.get(code, f"Google Calendar error {code}.")
        return {"status": "error", "message": msg}
    except (ValueError, TimeoutError) as ex:
        return {"status": "error", "message": str(ex)}


@mcp.tool()
async def list_events(date: str, timezone: str = service.DEFAULT_TZ, days: int = 1) -> dict:
    """List events on the shared calendar starting on `date` (YYYY-MM-DD) for `days` days.
    Each event has its id, title, owner, and a human-readable time label."""
    def go(user):
        start = service.parse_dt(date, timezone)
        evs = service.list_events(user, start, start + timedelta(days=max(1, min(days, 14))))
        return {"status": "ok", "timezone": timezone, "you": user["email"],
                "events": [_row(e, timezone, user["email"]) for e in evs if not e["all_day"]]}
    return await _run(go)


@mcp.tool()
async def create_event(title: str, start: str, end: str, timezone: str = service.DEFAULT_TZ, description: str = "") -> dict:
    """Book an event. start/end are ISO 8601 wall-clock times in `timezone` (e.g. 2026-12-05T15:00).
    Returns status "booked", or status "conflict" with who holds the slot and suggested free alternatives."""
    def go(user):
        ev = service.create_event(user, title, start, end, timezone, description, source="mcp")
        return {"status": "booked", "event": _row(ev, timezone, user["email"])}
    return await _run(go)


@mcp.tool()
async def update_event(event_id: str, title: str | None = None, start: str | None = None, end: str | None = None,
                       timezone: str = service.DEFAULT_TZ, description: str | None = None) -> dict:
    """Edit or reschedule an event by id. Give only what changes; if only `start` is given the duration is kept.
    Returns status "updated", or status "conflict" with alternatives."""
    def go(user):
        ev = service.update_event(user, event_id, title, start, end, timezone, description, source="mcp")
        return {"status": "updated", "event": _row(ev, timezone, user["email"])}
    return await _run(go)


@mcp.tool()
async def delete_event(event_id: str) -> dict:
    """Cancel (delete) an event by id."""
    def go(user):
        ev = service.delete_event(user, event_id, source="mcp")
        return {"status": "deleted", "event": _row(ev, ev["timezone"], user["email"])}
    return await _run(go)


class MCPApp:
    """ASGI endpoint for /mcp. A class instance (not a function) so Starlette treats it as a raw ASGI app."""

    _security = TransportSecuritySettings(enable_dns_rebinding_protection=False)  # SDK default only allows localhost

    async def __call__(self, scope, receive, send):
        headers = dict(scope["headers"])
        auth = headers.get(b"authorization", b"").decode()
        key = auth[7:].strip() if auth.lower().startswith("bearer ") else \
            parse_qs(scope.get("query_string", b"").decode()).get("key", [""])[0]
        user = await anyio.to_thread.run_sync(db.user_by_api_key, key) if key else None
        if not user:
            await JSONResponse({"error": "Missing or invalid API key. Generate one on the calendar site's Connect page."},
                               status_code=401)(scope, receive, send)
            return
        _user.set(user)
        # A fresh stateless manager per request: needs no ASGI lifespan, which serverless hosts may not run.
        sm = StreamableHTTPSessionManager(app=mcp._lowlevel_server, json_response=True, stateless=True,
                                          security_settings=self._security)
        async with sm.run():
            await sm.handle_request(scope, receive, send)


mcp_app = MCPApp()
