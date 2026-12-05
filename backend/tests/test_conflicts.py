from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.conflicts import find_conflicts, overlaps, suggest_slots

IST = ZoneInfo("Asia/Kolkata")
NY = ZoneInfo("America/New_York")
PAST = datetime(2000, 1, 1, tzinfo=timezone.utc)  # "now" far in the past so no slot is skipped


def at(h, m=0, tz=IST, day=10):
    return datetime(2026, 12, day, h, m, tzinfo=tz)


def ev(id, s, e, **kw):
    return {"id": id, "title": id, "start": s, "end": e, **kw}


A = ev("a", at(14, 30), at(15, 30), owner_email="a@x.com")  # User A 2:30-3:30 PM IST


@pytest.mark.parametrize("s,e", [
    (at(14), at(15)),          # partial overlap at start (the spec's example)
    (at(15), at(16)),          # partial overlap at end
    (at(14, 45), at(15, 15)),  # contained
    (at(14), at(16)),          # containing
    (at(14, 30), at(15, 30)),  # identical
])
def test_overlap_detected(s, e):
    assert find_conflicts(s, e, [A]) == [A]


@pytest.mark.parametrize("s,e", [
    (at(13, 30), at(14, 30)),  # ends exactly when A starts
    (at(15, 30), at(16, 30)),  # starts exactly when A ends
])
def test_back_to_back_is_not_conflict(s, e):
    assert find_conflicts(s, e, [A]) == []


def test_timezones_compare_by_instant():
    # 09:00-10:00 UTC == 14:30-15:30 IST -> same instant as A
    s = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
    assert find_conflicts(s, s + timedelta(hours=1), [A]) == [A]
    # 10:00-11:00 UTC == 15:30-16:30 IST -> back-to-back with A
    s = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
    assert find_conflicts(s, s + timedelta(hours=1), [A]) == []


def test_edit_excludes_itself():
    assert find_conflicts(at(15), at(16), [A], exclude_id="a") == []


def test_all_day_events_do_not_block():
    allday = ev("d", at(0), at(0, day=11), all_day=True)
    assert find_conflicts(at(10), at(11), [allday]) == []


def test_naive_and_inverted_rejected():
    with pytest.raises(ValueError):
        find_conflicts(datetime(2026, 12, 10, 14), datetime(2026, 12, 10, 15), [A])
    with pytest.raises(ValueError):
        find_conflicts(at(15), at(14), [A])


def test_suggestions_for_spec_example():
    slots = suggest_slots(at(14), at(15), [A], "Asia/Kolkata", now=PAST)
    assert len(slots) >= 2
    for s, e in slots:
        assert e - s == timedelta(hours=1)
        assert not find_conflicts(s, e, [A])
        assert at(9) <= s and e <= at(18)
        assert s.date() == at(14).date()
    # Closest to 14:00 first: 13:30-14:30 (30 min away, back-to-back with A), then 13:00, then 15:30.
    assert slots == [(at(13, 30), at(14, 30)), (at(13), at(14)), (at(15, 30), at(16, 30))]


def test_suggestions_use_request_timezone_working_hours():
    # Request in New York time: working hours are 9-18 New York, not IST
    s = datetime(2026, 12, 10, 10, tzinfo=NY)
    slots = suggest_slots(s, s + timedelta(hours=1), [], "America/New_York", now=PAST)
    assert slots[0][0] == s
    for a, b in slots:
        assert a.tzinfo.key == "America/New_York" and 9 <= a.hour and b.hour <= 18


def test_full_day_gives_no_suggestions():
    busy = ev("busy", at(9), at(18))
    assert suggest_slots(at(10), at(11), [busy], "Asia/Kolkata", now=PAST) == []


def test_slot_right_after_odd_end_time():
    odd = ev("odd", at(9), at(17, 10))
    slots = suggest_slots(at(10), at(10, 30), [odd], "Asia/Kolkata", now=PAST)
    assert (at(17, 10), at(17, 40)) in slots


def test_past_slots_skipped_today():
    now = at(15, 0)
    slots = suggest_slots(at(14), at(15), [A], "Asia/Kolkata", now=now)
    assert slots and all(s >= now for s, _ in slots)


def test_dst_day_wall_clock():
    # 8 Mar 2026: New York jumps 02:00 -> 03:00. Working-hour bounds stay 9-18 local.
    s = datetime(2026, 3, 8, 9, tzinfo=NY)
    slots = suggest_slots(s, s + timedelta(hours=9), [], "America/New_York", now=PAST)
    assert slots == [(s, datetime(2026, 3, 8, 18, tzinfo=NY))]


def test_overlaps_helper():
    assert overlaps(at(14), at(15), at(14, 59), at(16))
    assert not overlaps(at(14), at(15), at(15), at(16))
