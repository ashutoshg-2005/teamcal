"""Event operations shared by the REST API and the MCP server."""
import os
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import db, google
from .conflicts import find_conflicts, suggest_slots

DEFAULT_TZ = "Asia/Kolkata"


class ConflictError(Exception):
    def __init__(self, payload: dict):
        super().__init__(payload["message"])
        self.payload = payload


def zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unknown time zone: {tz!r} (use an IANA name like Asia/Kolkata)")


def parse_dt(value: str, tz: str) -> datetime:
    """ISO 8601. A value without an offset is wall-clock time in `tz`."""
    d = datetime.fromisoformat(value)
    return d if d.tzinfo else d.replace(tzinfo=zone(tz))


def _clock(d: datetime) -> str:
    return d.strftime("%I:%M %p").lstrip("0")


def label(start: datetime, end: datetime, tz: str) -> str:
    z = zone(tz)
    s, e = start.astimezone(z), end.astimezone(z)
    return f"{s:%a %d %b}, {_clock(s)} – {_clock(e)} {s:%Z}"


def normalize(g: dict, people: dict) -> dict:
    s, e = g["start"], g["end"]
    all_day = "date" in s
    if all_day:
        start = datetime.fromisoformat(s["date"]).replace(tzinfo=timezone.utc)
        end = datetime.fromisoformat(e["date"]).replace(tzinfo=timezone.utc)
    else:
        start, end = datetime.fromisoformat(s["dateTime"]), datetime.fromisoformat(e["dateTime"])
    owner = (g.get("extendedProperties", {}).get("shared", {}).get("ownerEmail")
             or g.get("creator", {}).get("email", ""))
    p = people.get(owner, {})
    return {
        "id": g["id"], "title": g.get("summary") or "(no title)", "description": g.get("description", ""),
        "start": start, "end": end, "all_day": all_day, "timezone": s.get("timeZone") or DEFAULT_TZ,
        "owner_email": owner, "owner_name": p.get("name") or owner or "unknown", "color": p.get("color", "#64748b"),
        "html_link": g.get("htmlLink"),
    }


def public(ev: dict) -> dict:
    fmt = (lambda d: d.date().isoformat()) if ev["all_day"] else (lambda d: d.isoformat())
    return {**ev, "start": fmt(ev["start"]), "end": fmt(ev["end"])}


def brief(ev: dict, tz: str) -> dict:
    return {
        "id": ev["id"], "title": ev["title"], "owner_email": ev["owner_email"], "owner_name": ev["owner_name"],
        "start": ev["start"].isoformat(), "end": ev["end"].isoformat(), "label": label(ev["start"], ev["end"], tz),
    }


# ---- reads -------------------------------------------------------------------

def list_events(user: dict, start: datetime, end: datetime) -> list[dict]:
    people = db.people()
    evs = [normalize(g, people) for g in google.list_events(user, start, end) if g.get("status") != "cancelled"]
    for ev in evs:  # flag overlaps that came in from outside (e.g. calendar.google.com)
        timed = not ev["all_day"] and ev["end"] > ev["start"]
        ev["overlaps"] = [o["id"] for o in find_conflicts(ev["start"], ev["end"], evs, ev["id"])] if timed else []
    return evs


# ---- writes ------------------------------------------------------------------

def _check(user: dict, title: str, start: datetime, end: datetime, tz: str, exclude_id: str | None, source: str) -> None:
    if end <= start:
        raise ValueError("End time must be after start time.")
    z = zone(tz)
    day_start = datetime.combine(start.astimezone(z).date(), time.min, z)
    evs = list_events(user, min(day_start, start), max(day_start + timedelta(days=1), end))
    clashes = find_conflicts(start, end, evs, exclude_id)
    if not clashes:
        return
    slots = suggest_slots(start, end, evs, tz, exclude_id)
    conflicts = [brief(c, tz) for c in clashes]
    message = "That time overlaps with " + "; ".join(f"{c['owner_name']}'s \"{c['title']}\" ({c['label']})" for c in conflicts) + "."
    payload = {
        "message": message,
        "requested": {"title": title, "start": start.isoformat(), "end": end.isoformat(), "timezone": tz,
                      "label": label(start, end, tz)},
        "conflicts": conflicts,
        "suggestions": [{"start": s.isoformat(), "end": e.isoformat(), "label": label(s, e, tz)} for s, e in slots],
    }
    db.log_conflict({"user": user["email"], "source": source, **payload})
    raise ConflictError(payload)


def _snapshot(ev: dict) -> dict:
    return {"title": ev["title"], "start": ev["start"], "end": ev["end"], "owner_email": ev["owner_email"]}


def create_event(user: dict, title: str, start: str, end: str, tz: str = DEFAULT_TZ,
                 description: str = "", source: str = "web") -> dict:
    s, e = parse_dt(start, tz), parse_dt(end, tz)
    body = {
        "summary": title, "description": description,
        "start": {"dateTime": s.isoformat(), "timeZone": tz}, "end": {"dateTime": e.isoformat(), "timeZone": tz},
        "extendedProperties": {"shared": {"ownerEmail": user["email"], "source": source}},
    }
    with db.calendar_lock(os.environ["SHARED_CALENDAR_ID"]):
        _check(user, title, s, e, tz, None, source)
        ev = normalize(google.insert_event(user, body), db.people())
    db.record_event(ev["id"], user["email"], source, "created", _snapshot(ev))
    return ev


def update_event(user: dict, event_id: str, title: str | None = None, start: str | None = None,
                 end: str | None = None, tz: str | None = None, description: str | None = None,
                 source: str = "web") -> dict:
    raw = google.get_event(user, event_id)
    cur = normalize(raw, db.people())
    tz = tz or cur["timezone"]
    s = parse_dt(start, tz) if start else cur["start"]
    # Moving only the start keeps the original duration.
    e = parse_dt(end, tz) if end else (s + (cur["end"] - cur["start"]) if start else cur["end"])
    # Resend existing shared props: a PATCH replaces the whole map, which would drop ownerEmail.
    shared = {**raw.get("extendedProperties", {}).get("shared", {}), "lastEditedBy": user["email"]}
    body: dict = {"extendedProperties": {"shared": shared}}
    if title is not None:
        body["summary"] = title
    if description is not None:
        body["description"] = description
    if (s, e) != (cur["start"], cur["end"]):
        body["start"] = {"dateTime": s.isoformat(), "timeZone": tz}
        body["end"] = {"dateTime": e.isoformat(), "timeZone": tz}
        with db.calendar_lock(os.environ["SHARED_CALENDAR_ID"]):
            _check(user, title or cur["title"], s, e, tz, event_id, source)
            ev = normalize(google.patch_event(user, event_id, body, raw.get("etag")), db.people())
    else:
        ev = normalize(google.patch_event(user, event_id, body, raw.get("etag")), db.people())
    db.record_event(ev["id"], user["email"], source, "updated", _snapshot(ev))
    return ev


def delete_event(user: dict, event_id: str, source: str = "web") -> dict:
    cur = normalize(google.get_event(user, event_id), db.people())
    google.delete_event(user, event_id)
    db.record_event(event_id, user["email"], source, "deleted", _snapshot(cur))
    return cur
