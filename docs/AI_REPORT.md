# AI Code Evaluation & Testing Report

Every entry below happened during this build (Dec 2026). Nothing is reconstructed or invented. Where
something was only checked by reading code, or only tested against fakes, the entry says so.

## 1. Tools used

| Tool                                                        | Used for                                                                                                                                                                                                                          |
| ----------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Claude Code** (Claude Opus 5.5) in the Claude desktop app | Planning, some code, tests, deploys, debugging, this report                                                                                                                                                                       |
| **Claude in Chrome** (browser extension)                    | Google Cloud console (OAuth consent screen, scopes, test users, OAuth client), Google Calendar (create and share the team calendar), accepting the MongoDB Atlas terms on Vercel, and live end-to-end testing of the deployed app |
| **Vercel CLI**                                              | Two projects, MongoDB Atlas marketplace integration, env vars (`--sensitive`, values piped from files and never printed), production deploys                                                                                      |
| **gcloud CLI**                                              | Create the GCP project and enable the Calendar API                                                                                                                                                                                |
| **modern-web-guidance** skill                               | Consulted before writing the frontend; its modal guidance shaped the native `<dialog>` (`showModal()`, scroll containment on the dialog and its backdrop)                                                                         |
| **pytest**, **mongomock**, FastAPI `TestClient`             | Offline tests against an in-memory Google Calendar fake                                                                                                                                                                           |

## 2. How the AI was directed

The work ran in Claude Code: plan mode first, then the user approved the plan, then the build.

### 2.1 The same work as full prompts

They describe exactly what was built and can be reused to reproduce or extend it. They were sent in this form.

**P1. Kickoff: tooling check and plan**

```text
Role: You are a senior full-stack engineer working in my repo with Claude Code, in plan mode.

Context: I have a 48-hour take-home (brief attached; never copy it into the repo). It asks for one
shared Google Calendar with conflict detection, a FastAPI + MongoDB backend, a Next.js frontend on
Vercel with no chatbot, and a remote MCP server plus a SKILL.md so Claude can manage the calendar
by voice. Deliverables: GitHub repo, live URLs, README, AI evaluation report, demo video.

Task:
1. Read the brief and list every MCP server, plugin, CLI and account the build needs.
2. Check that each one works in this session: connected, authenticated, and able to make a
   read-only call. For anything missing, say what it takes and which steps only I can do.
3. Write a phased plan: Google Cloud and calendar setup, conflict engine, backend, MCP server and
   skill, frontend, deploy, docs, verification.
4. Ask me about anything ambiguous instead of planning around a guess (second test user, AI host,
   database host, which "Google MCP").

Constraints:
- No code until I approve the plan.
- You may use Claude in Chrome on my Google account to create keys and configure the console. Ask
  me before anything outward-facing: accepting terms, sharing the calendar, public repos, email.
- Secrets go only into Vercel env vars and git-ignored .env files. Never print them.
- I am the only author of every commit. No co-author trailers.

Done when: a plan file with the phases, a tooling table (status and action for each tool), and my
open questions.
```

**P2. Conflict engine, test-first**

```text
Task: Write backend/app/conflicts.py as pure functions (no I/O). Write tests/test_conflicts.py first.

Rules:
- Compare instants in UTC. Requests carry an IANA time zone (default Asia/Kolkata); a time without
  an offset is read in that zone.
- Overlap means start1 < end2 and start2 < end1, so back-to-back meetings (14:00-15:00 and
  15:00-16:00) are allowed.
- An edited event never conflicts with its own earlier version.
- All-day events do not block timed bookings.
- On a clash, return every conflicting event (title, owner, time) and 2-3 alternative slots: same
  length, same local day, inside 09:00-18:00 in the requester's zone, never in the past, nearest
  to the requested start first, ties going to the later slot.

Tests must cover: partial, contained and identical overlaps; back-to-back on both sides; the same
instant given in IST and in UTC; an edit excluding itself; a full day returning no suggestions;
today skipping past slots; and the brief's example (A holds 14:30-15:30, B asks for 14:00-15:00,
so the suggestions are 13:30, 13:00, 15:30).

Done when: pytest is green and every rule above has a test that fails if the rule breaks.
```

**P3. Backend: API, Google Calendar and MongoDB**

```text
Context: Google Calendar is the source of truth. MongoDB Atlas (via the Vercel Marketplace) holds
users, API key hashes, event history, the conflict log and write locks.

Task: Build the FastAPI app in backend/, deployable on Vercel's Python runtime.

Requirements:
- Google OAuth with openid, email, profile and calendar.events, offline access, and a verified
  state parameter. Store each refresh token Fernet-encrypted. Use a signed httpOnly session cookie.
- Write events with the acting user's own token so calendar.google.com shows the real creator.
  Also store the owner in extendedProperties.shared.ownerEmail.
- Routes: GET/POST/PATCH/DELETE /events, GET /me, GET /users, POST /me/api-key. 409 with conflicts
  and suggestions on a clash, 422 on bad input, 401 without a session.
- Give each user a stable colour. Keep per-event history (who, what, via web or MCP).
- Run check-then-write under a per-calendar MongoDB lock whose TTL outlasts the worst case under
  the lock, so two writers can't both pass the check.
- Send Google's etag as If-Match on edits. Map a 412 to "Someone else changed this event just now.
  Refresh and try again."
- Moving only the start keeps the duration. Edits must not drop existing extendedProperties.

Constraints: when unsure of a library API, read the installed source instead of relying on memory.
No new dependency for what a few lines can do.

Tests: FastAPI TestClient, mongomock and an in-memory Google fake with etags. No network.

Done when: all tests pass and the README API table matches the routes.
```

**P4. Remote MCP server and Claude skill**

```text
Task: Expose the backend's service functions over MCP at /mcp on the deployed API, and write
skill/shared-calendar/SKILL.md.

Requirements:
- Streamable HTTP, stateless, JSON responses, so it runs on serverless with no lifespan or sticky
  sessions. Check the installed mcp SDK version's API before writing code.
- Auth: a per-user API key, stored only as a sha256 hash, sent as "Authorization: Bearer <key>"
  or as ?key= (claude.ai custom connectors can't set headers). Missing or wrong key: 401.
- Tools: list_events(date, timezone, days), create_event(title, start, end, timezone,
  description), update_event(event_id, ...), delete_event(event_id). Each call acts as the key's
  owner and follows the same conflict rules as the REST API.
- Return a clash as data, {status: "conflict", message, conflicts, suggestions}, so Claude can read
  it back and book whichever option the user picks.
- SKILL.md: resolve relative dates from today in the user's zone; list events before any edit or
  delete and never guess an ID; on a conflict, say who holds the slot and number the alternatives;
  book the chosen one on the next turn; confirm with exact times.

Done when: tests cover initialize, tools/list, a cross-user conflict, booking a suggestion, update,
delete and bad keys, and the connector works from Claude by voice.
```

**P5. Frontend**

```text
Task: Build the Next.js app in frontend/ and deploy it on Vercel. Before writing UI, search
modern-web-guidance for dialogs, forms, time-zone input and polling, and follow what applies.

Requirements:
- Sign in with Google. Rewrite /api/* to the backend so requests stay same-origin and the session
  cookie works without CORS.
- Day and week views. Each event in its owner's colour, with a legend. Flag overlaps among events
  created directly on calendar.google.com.
- Live updates: poll every 5 s while the tab is visible, refetch on focus, a Refresh button and a
  "last synced" time.
- A native <dialog> to create, edit and delete: title, start, end, IANA time zone (default
  Asia/Kolkata, validated with Intl.DateTimeFormat rather than a fixed list) and description.
- On a 409, show a warning banner naming who holds each clashing slot, with the alternatives as
  one-click buttons that book them.
- A Connect Claude page that generates the MCP key (shown once) and shows the connector URL and
  the Claude Desktop config.
- No chatbot or AI UI anywhere.

Done when: it builds and deploys, and a run in Chrome as two users shows the banner and books a
suggestion.
```

**P6. Deploy and configure**

```text
Task: Deploy two Vercel projects (backend/ and frontend/), add MongoDB Atlas through the Vercel
Marketplace, set every env var, create the Google OAuth client and the shared team calendar.

Constraints:
- Pipe secrets into `vercel env add --sensitive` from files. Never print them in chat or logs.
- Ask me before each outward-facing step: accepting Google's API Services User Data Policy,
  accepting the Atlas terms, sharing the calendar with User B, making the GitHub repo public.
- For steps only I can do (2-step verification, CLI logins), tell me exactly what to run and wait.

Done when: /health answers, both test users can sign in, and /events without a session returns 401.
```

**P7. Audit pass and live verification**

```text
Task: Review the AI-written code as a skeptical senior reviewer, focusing on the three risks the
brief names: time-zone mismatches, OAuth token refresh, and sync races (concurrent writes, stale
reads). For each real problem, explain it, fix the root cause, add a regression test, and log it
in docs/AI_REPORT.md as symptom, cause and fix.

Then verify on production in Chrome with two real accounts: create, edit and delete, plus a
cross-user conflict in the web app and through MCP. Confirm calendar.google.com reflects each change.

Rules: log only bugs that actually happened. Say when something was checked only by reading code
or only against fakes. Paste real pytest output.

Done when: the suite is green over 5 consecutive runs and every live check is recorded with its date.
```

**P8. Documentation**

```text
Task: Write README.md (architecture diagram, conflict rules, API table, connecting Claude, local
run, deploy, known limits) and docs/AI_REPORT.md (tools, prompts, bug log, audit, edge-case tests,
live verification, test output, takeaways).

Constraints: accurate to the code as it is now. No secrets, no personal email addresses, and no
text copied from the brief.
```

## 3. Bug & issue log

| #   | Found by                          | Area                   | Symptom                                                                                                                                                                                           | Cause                                                                                                                                                        | Fix                                                                                                                                                                                                                                                                                               |
| --- | --------------------------------- | ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | First test run                    | Env / timezones        | `ZoneInfoNotFoundError: 'Asia/Kolkata'`                                                                                                                                                           | Windows has no system IANA database; `zoneinfo` falls back to the `tzdata` package, which wasn't installed                                                   | Added `tzdata` to `requirements.txt` (also protects minimal Linux runtimes)                                                                                                                                                                                                                       |
| 2   | Setup                             | Env                    | `python -m venv` produced a `bin/` layout with no `Scripts\python.exe`                                                                                                                            | `python` on PATH was the MSYS2 build, not Windows CPython                                                                                                    | Create the venv with the Windows launcher, `py -3.13`                                                                                                                                                                                                                                             |
| 3   | Unit test                         | Slot suggestions       | For the spec example (A holds 14:30–15:30, B asks 14:00–15:00) all 3 suggestions were _before_ 14:00                                                                                              | Ties in distance (12:30 and 15:30 are both 90 min away) were broken toward the earlier time                                                                  | Ties now go to the later slot, giving 13:30, 13:00, 15:30; locked in by `test_suggestions_for_spec_example`                                                                                                                                                                                       |
| 4   | Import error                      | MCP SDK                | The installed `mcp` is 2.3.0, and `from mcp.server.fastmcp import FastMCP` raises `ModuleNotFoundError`                                                                                           | v2 renamed FastMCP to `MCPServer` and changed APIs; the assistant's knowledge was v1-era                                                                     | Read the installed SDK source before writing the server; use `mcp.server.mcpserver.MCPServer`                                                                                                                                                                                                     |
| 5   | Reading SDK source, before deploy | MCP on serverless      | `streamable_http_app()` turns on DNS-rebinding protection that only allows `localhost` Host headers, and the session manager raises unless `run()` is active (normally done in the ASGI lifespan) | SDK defaults assume a local, long-running server                                                                                                             | `MCPApp` builds a stateless JSON session manager per request with explicit transport settings and no lifespan dependency; covered by the `test_mcp_*` tests                                                                                                                                       |
| 6   | Code review, before first run     | Google PATCH semantics | Editing an event would have dropped `extendedProperties.shared.ownerEmail`                                                                                                                        | Calendar PATCH replaces the whole `shared` map, and the edit sent only `lastEditedBy`                                                                        | Merge the existing shared props into the patch; `test_edit_excludes_self_keeps_duration_and_owner` asserts the owner survives another user's edit                                                                                                                                                 |
| 7   | `npm install` output              | Frontend deps          | Got react@7.1.5 next to core/timegrid@6.1.22                                                                                                                                                      | FullCalendar 7 became `latest` for only some packages, and v7 also needs a Temporal polyfill                                                                 | Pinned all four packages to 6.1.22 with `--save-exact`                                                                                                                                                                                                                                            |
| 8   | **Live test in Chrome**           | Event form             | Booking with time zone `Asia/Kolkata` failed in the browser: "Pick a time zone from the list". The app's own default zone was rejected                                                            | The form checked membership in `Intl.supportedValuesOf('timeZone')`, and Chrome lists legacy ICU names there (`Asia/Calcutta`, `Europe/Kiev`, `Asia/Saigon`) | Validate with `new Intl.DateTimeFormat('en', {timeZone})` in a try/catch, which accepts canonical names and aliases. The backend's `zoneinfo` already accepted both (checked)                                                                                                                     |
| 9   | Audit run                         | Tests                  | `test_login_stores_encrypted_refresh_token` failed once in a full run and passed alone                                                                                                            | The AI-written assertion checked that `"r-"` was absent from a random Fernet ciphertext, and base64url output contains `r-` by chance about 3% of the time   | Assert that the actual plaintext token isn't stored. Then 5 consecutive full runs, all green                                                                                                                                                                                                      |
| 10  | Audit pass (§4)                   | Write lock             | Lock TTL (15 s) was shorter than the worst case under the lock                                                                                                                                    | Under the lock: token refresh, list, then write, each with a 15 s HTTP timeout. A slow holder's lock looked stale, so a second writer could take it          | TTL raised to 60 s, with the reasoning in the docstring. The lock is still released by token, so a late holder can't delete someone else's lock                                                                                                                                                   |
| 11  | Audit pass (§4)                   | Concurrent edits       | Two people editing the same event at once: the later save silently overwrote the earlier one                                                                                                      | `update_event` read the event, then patched it without a precondition                                                                                        | PATCH sends `If-Match: <etag>` from the read. Google returns 412, which the API maps to "Someone else changed this event just now. Refresh and try again." (the MCP tool says the same). `test_concurrent_edit_is_not_lost` covers it; checked live that real Google etags don't cause false 412s |

## 4. Audit pass on the AI-written code

The brief names three risks. After the backend worked end to end, Claude re-read `service.py`,
`google.py`, `db.py` and `conflicts.py` against each one.

**Timezone mismatch: no defect found.**

- Every comparison is between aware datetimes converted to UTC; naive inputs to the engine raise
  instead of guessing.
- An API time without an offset is read as wall time in the request's `timezone`. A time with an
  offset is used as given.
- Working hours (09:00–18:00) and "same day" are computed in the **requester's** zone, not the
  server's or the calendar's. The conflict window covers that whole local day, plus the event
  itself if it runs past midnight.
- Labels shown to people are formatted in the requester's zone with the zone abbreviation
  ("2:30 PM – 3:30 PM IST").
- The browser converts a suggestion back to wall time in the form's zone with `Intl` (`wallTime`),
  not with the browser's own zone. The live test ran in a browser set to Asia/Dubai while booking in IST.
- A DST day keeps wall-clock suggestions (`test_dst_day_wall_clock`).
- The one real timezone bug was in the frontend's validation (#8), found live.

**OAuth token refresh: no defect found; limits documented.**

- Access tokens are cached per user per warm instance and refreshed 60 s before expiry.
- A 401 from Calendar evicts the cached token and retries once.
- `invalid_grant` (revoked, or the 7-day Testing-mode expiry) becomes `GoogleAuthExpired`. That
  surfaces as a 401 `reauth` response (the web app shows the sign-in card) or an MCP tool error
  telling the user to sign in again.
- Refresh tokens are stored Fernet-encrypted. Sign-in always uses `prompt=consent`, so a fresh
  refresh token replaces a dead one.
- The callback refuses a sign-in where the user unticked the calendar permission on Google's
  granular consent screen (`calendar_permission_required`).

**Sync races: two defects found and fixed (#10, #11).**

- Check-then-write is serialised per calendar by a MongoDB lock whose acquisition is atomic, an
  `insert_one` on a unique `_id`. It works across serverless instances.
- The conflict check reads Google, the source of truth, under the lock, never a cache. A stale
  browser view (polled every 5 s) therefore can't cause a double booking: the server re-checks.
- Edits made directly on calendar.google.com bypass the check by design. The web app flags them
  as overlapping (`overlaps`, ⚠ in the UI) so people see them.

## 5. Edge cases covered by tests

These are cases the tests check by design. They are not bugs.

| Case                                                                                                             | Test                                                                            |
| ---------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Partial, contained, containing and identical overlaps                                                            | `test_overlap_detected[*]`                                                      |
| Back-to-back on either side is allowed                                                                           | `test_back_to_back_is_not_conflict[*]`, `test_back_to_back_and_utc_input`       |
| Same instant in IST and UTC counts as a conflict                                                                 | `test_timezones_compare_by_instant`                                             |
| Editing an event doesn't conflict with itself                                                                    | `test_edit_excludes_itself`, `test_edit_excludes_self_keeps_duration_and_owner` |
| All-day events don't block timed bookings                                                                        | `test_all_day_events_do_not_block`                                              |
| Naive or inverted ranges are rejected                                                                            | `test_naive_and_inverted_rejected`, `test_validation`                           |
| Spec example gives the expected alternatives                                                                     | `test_suggestions_for_spec_example`                                             |
| Working hours follow the requester's zone (New York)                                                             | `test_suggestions_use_request_timezone_working_hours`                           |
| Fully booked day gives no suggestions                                                                            | `test_full_day_gives_no_suggestions`                                            |
| Odd end times (17:10) produce a slot right after                                                                 | `test_slot_right_after_odd_end_time`                                            |
| Past times today are never suggested                                                                             | `test_past_slots_skipped_today`                                                 |
| DST transition day                                                                                               | `test_dst_day_wall_clock`                                                       |
| Cross-user 409 names the owner, then a suggestion books                                                          | `test_cross_user_conflict_returns_owner_and_suggestions`                        |
| Overlaps created outside the app are flagged                                                                     | `test_list_shows_owner_color_and_external_overlap`                              |
| Concurrent edit is refused, not lost                                                                             | `test_concurrent_edit_is_not_lost`                                              |
| Not signed in, or a forged OAuth state                                                                           | `test_requires_login`, `test_bad_oauth_state_rejected`                          |
| Refresh token stored encrypted                                                                                   | `test_login_stores_encrypted_refresh_token`                                     |
| MCP without a key, or with a bad key, gets 401                                                                   | `test_mcp_rejects_missing_or_bad_key`                                           |
| Full MCP flow (init, list tools, conflict via `?key=`, book a suggestion, list, update, delete) with attribution | `test_mcp_conflict_flow_and_attribution`                                        |

## 6. Live verification on production (4 Dec 2026)

Run with real Google accounts against https://teamcal-web-ten.vercel.app and https://teamcal-api.vercel.app:

1. User A signed in with Google (Testing-mode warning, then granular consent with the calendar box ticked).
2. User A booked "Design review" for 5 Dec, 14:30–15:30 IST. The browser was in Asia/Dubai and
   showed it at 1:00–2:00 PM, which is the correct conversion. _Here the form bug #8 was found and fixed._
3. User B signed in in the same browser; the legend showed both people. B asked for "Client call",
   14:00–15:00 IST. The banner said Ashutosh already booked "Design review" (Sat 05 Dec, 2:30 PM –
   3:30 PM IST) and offered **1:30–2:30, 1:00–2:00, 3:30–4:30 PM IST**. Clicking the third option
   booked it back-to-back with A's event, in B's colour.
4. calendar.google.com (User A) showed both events on Team Shared Calendar.
5. MCP over HTTPS, as JSON-RPC calls from the signed-in page through `/api/mcp`, with a key
   generated on `/connect`:
   - No key and a bad key both returned 401.
   - `initialize` returned protocol 2025-06-18 and server `shared-calendar`.
   - `tools/list` returned the 4 tools.
   - `create_event` at 14:00–15:00 with the key in `?key=` returned `conflict`, naming Ashutosh's "Design review".
   - `list_events` returned both events with their owners.
   - Create returned `booked`, update returned `updated` (moving only the start kept the 30 min
     duration), a clashing move returned `conflict` with 3 suggestions, and delete returned `deleted`.
6. After the etag change (#11): REST create 201, rename 200, move 200 (duration kept), delete 204.
   Real Google etags don't trigger false 412s.

Not yet done at the time of writing: driving the connector from claude.ai by voice with the skill
installed. That is recorded in the demo video.

## 7. Test results

`python -m pytest tests -v` (backend), final run:

```
collected 30 items

tests/test_api.py::test_requires_login PASSED
tests/test_api.py::test_login_stores_encrypted_refresh_token PASSED
tests/test_api.py::test_bad_oauth_state_rejected PASSED
tests/test_api.py::test_cross_user_conflict_returns_owner_and_suggestions PASSED
tests/test_api.py::test_back_to_back_and_utc_input PASSED
tests/test_api.py::test_list_shows_owner_color_and_external_overlap PASSED
tests/test_api.py::test_edit_excludes_self_keeps_duration_and_owner PASSED
tests/test_api.py::test_concurrent_edit_is_not_lost PASSED
tests/test_api.py::test_delete_then_404 PASSED
tests/test_api.py::test_validation PASSED
tests/test_api.py::test_mcp_rejects_missing_or_bad_key PASSED
tests/test_api.py::test_mcp_conflict_flow_and_attribution PASSED
tests/test_conflicts.py::test_overlap_detected[s0-e0] PASSED
tests/test_conflicts.py::test_overlap_detected[s1-e1] PASSED
tests/test_conflicts.py::test_overlap_detected[s2-e2] PASSED
tests/test_conflicts.py::test_overlap_detected[s3-e3] PASSED
tests/test_conflicts.py::test_overlap_detected[s4-e4] PASSED
tests/test_conflicts.py::test_back_to_back_is_not_conflict[s0-e0] PASSED
tests/test_conflicts.py::test_back_to_back_is_not_conflict[s1-e1] PASSED
tests/test_conflicts.py::test_timezones_compare_by_instant PASSED
tests/test_conflicts.py::test_edit_excludes_itself PASSED
tests/test_conflicts.py::test_all_day_events_do_not_block PASSED
tests/test_conflicts.py::test_naive_and_inverted_rejected PASSED
tests/test_conflicts.py::test_suggestions_for_spec_example PASSED
tests/test_conflicts.py::test_suggestions_use_request_timezone_working_hours PASSED
tests/test_conflicts.py::test_full_day_gives_no_suggestions PASSED
tests/test_conflicts.py::test_slot_right_after_odd_end_time PASSED
tests/test_conflicts.py::test_past_slots_skipped_today PASSED
tests/test_conflicts.py::test_dst_day_wall_clock PASSED
tests/test_conflicts.py::test_overlaps_helper PASSED

============================= 30 passed in 1.29s ==============================
```

The frontend type-checks with `tsc --noEmit`. It has no unit tests; it was exercised live (§6).

## 8. Takeaways on the AI's output

- **Stale API knowledge was the main source of errors** (#4, #5, #7). It was caught by reading the
  installed package source and version metadata rather than trusting memory.
- **The fake can't catch what it doesn't model.** The in-memory Google fake let bug #8 (a browser
  quirk) and the missing etag (#11) pass. Bug #8 surfaced only on a live run in a real browser, and
  the etag gap only in a deliberate read-through for races.
- **AI-written tests need review too** (#9): a plausible-looking assertion that was randomly flaky.
