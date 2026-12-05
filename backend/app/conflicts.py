"""Pure conflict detection + alternative slot suggestion. No I/O.

Events are dicts: {"id", "title", "start", "end", "all_day"?, "owner_email"?, ...}
with timezone-aware datetimes. Everything is compared in UTC: Python compares
two aware datetimes that share a tzinfo object as *naive* wall times, which is
wrong across DST changes, so we never rely on that.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

WORK_START = time(9, 0)
WORK_END = time(18, 0)
STEP = timedelta(minutes=30)


def utc(d: datetime) -> datetime:
    if d.tzinfo is None:
        raise ValueError(f"naive datetime not allowed: {d!r}")
    return d.astimezone(timezone.utc)


def overlaps(s1: datetime, e1: datetime, s2: datetime, e2: datetime) -> bool:
    # Strict: 14:00-15:00 and 15:00-16:00 touch but do not overlap.
    return utc(s1) < utc(e2) and utc(s2) < utc(e1)


def find_conflicts(start: datetime, end: datetime, events: list[dict], exclude_id: str | None = None) -> list[dict]:
    if utc(end) <= utc(start):
        raise ValueError("end must be after start")
    return [
        ev for ev in events
        if ev["id"] != exclude_id and not ev.get("all_day")  # all-day events don't block time slots
        and overlaps(start, end, ev["start"], ev["end"])
    ]


def suggest_slots(
    start: datetime,
    end: datetime,
    events: list[dict],
    tz: str,
    exclude_id: str | None = None,
    n: int = 3,
    now: datetime | None = None,
) -> list[tuple[datetime, datetime]]:
    """Free slots of the same length, same local day, inside working hours,
    closest to the requested start first. Returned in the request's tz."""
    zone = ZoneInfo(tz)
    duration = utc(end) - utc(start)
    day: date = start.astimezone(zone).date()
    day_open = utc(datetime.combine(day, WORK_START, zone))
    day_close = utc(datetime.combine(day, WORK_END, zone))
    now = utc(now or datetime.now(timezone.utc))

    # Candidates: every 30 min on the grid, plus right after each existing event ends.
    candidates = set()
    t = day_open
    while t < day_close:
        candidates.add(t)
        t += STEP
    candidates |= {utc(ev["end"]) for ev in events if not ev.get("all_day")}

    free = [
        c for c in candidates
        if day_open <= c and c + duration <= day_close and c >= now
        and not find_conflicts(c, c + duration, events, exclude_id)
    ]
    # Nearest first; on a tie prefer the later slot (postponing beats moving earlier).
    s0 = utc(start)
    free.sort(key=lambda c: (abs(c - s0), c < s0))
    return [(c.astimezone(zone), (c + duration).astimezone(zone)) for c in free[:n]]
