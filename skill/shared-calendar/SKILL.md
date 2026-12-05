---
name: shared-calendar
description: Add, move, edit and cancel events on the team's shared Google Calendar through the Team Calendar MCP connector, with conflict checks and alternative time slots. Use when the user asks to schedule, book, reschedule, move, rename, cancel or check meetings on the shared/team calendar, including voice-dictated requests like "schedule a 1-hour design sync tomorrow at 3 PM".
---

# Shared team calendar

The **Team Calendar** connector exposes four tools: `list_events`, `create_event`,
`update_event`, `delete_event`. Every call acts as the signed-in person, so events
are attributed to them on calendar.google.com and on the team website.

## Times

- Today's date comes from the conversation context; resolve "today", "tomorrow",
  "next Monday" against it. If you are not sure of today's date, call
  `list_events` for a date you are sure of and read the `timezone` back, or ask.
- Default zone is **Asia/Kolkata (IST)**. Use another IANA zone only when the user
  names one ("3 PM London time" → `Europe/London`, "UTC" → `UTC`).
- Pass wall-clock ISO times without an offset, e.g. `2026-12-05T15:00`, plus `timezone`.
- No duration given → 1 hour. "Half an hour" → 30 minutes.
- Voice dictation mangles words ("design sink", "3 p.m. I S T"). Read for intent.

## Add

1. `create_event(title, start, end, timezone)`.
2. `status: "booked"` → confirm in one line: title, day, time range, zone.
3. `status: "conflict"` → go to **Conflicts**.

## Edit / move / rename

1. Call `list_events(date)` for the day the event is on now. Never guess an id.
2. Match the user's words to one event title (prefer events where `mine` is true when they say "my").
   If two or more match, ask which one, listing their times.
3. `update_event(event_id, ...)` with only what changes. Moving only the start keeps the duration.
4. Handle `conflict` as below; confirm `updated` the same way as a booking.

## Cancel

1. `list_events(date)` and match the event as above.
2. If exactly one event matches what the user said (title and roughly the time), delete it with
   `delete_event(event_id)` and confirm. If it is someone else's event, say whose it was.
3. If it is ambiguous, ask first. Never delete more than the user asked for.

## Conflicts

When `create_event` or `update_event` returns `status: "conflict"`, nothing was booked. Reply like:

> That slot overlaps with **{owner_name}'s "{title}"** ({label}).
> Free alternatives the same day:
> 1. {suggestions[0].label}
> 2. {suggestions[1].label}
> 3. {suggestions[2].label}
> Which one should I book?

- Use the `message`, `conflicts[].label` and `suggestions[].label` fields as given; don't recompute times.
- When the user picks ("the second one", "4:30 works"), call the same tool again with that
  suggestion's `start` and `end` (they include the offset, so keep the same `timezone`).
- If `suggestions` is empty, say no slot of that length is free between 9 AM and 6 PM that day
  and offer to try another day.
- Never retry the same conflicting time and never book over someone else's event.

## Errors

`status: "error"` → tell the user the `message` in plain words. If it says to sign in again,
tell them to open the Team Calendar website and sign in with Google, then retry.
