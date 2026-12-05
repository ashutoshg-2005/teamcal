# Team Calendar: shared Google Calendar with conflict checks and a Claude MCP server

One shared Google Calendar for a team. People book time from a web app or by talking to Claude,
and every write is checked for overlaps first. A clash comes back with who holds the slot and
free alternatives inside working hours.

| | URL |
|---|---|
| Web app | https://teamcal-web-ten.vercel.app |
| API (FastAPI) | https://teamcal-api.vercel.app (`/health`) |
| MCP endpoint (Streamable HTTP) | `https://teamcal-api.vercel.app/mcp` + personal key, see [Connect Claude](#connect-claude) |

> The Google OAuth app is in **Testing** mode, so only listed test users can sign in.
> Reviewers: send the Gmail address you want to use and it will be added as a test user.

## How it fits together

```mermaid
flowchart LR
  U1[User A browser] -->|same-origin /api/*| W[Next.js on Vercel]
  U2[User B browser] --> W
  W -->|rewrite| API[FastAPI on Vercel<br/>Python, bom1]
  C[Claude: claude.ai / Desktop<br/>+ shared-calendar skill] -->|MCP over HTTPS<br/>per-user key| API
  API -->|acting user's OAuth token| G[(Google Calendar<br/>Team Shared Calendar)]
  API --> M[(MongoDB Atlas<br/>users, keys, history, locks, conflict log)]
```

- **Google Calendar is the source of truth.** Events are written with the acting user's own OAuth
  token, so calendar.google.com shows the real creator. The owner is also stored in
  `extendedProperties.shared.ownerEmail`.
- **MongoDB** holds users (each with a colour, a Fernet-encrypted refresh token and a sha256 hash of
  their API key), per-event history (who did what, via web or MCP), a conflict log and the write lock.
- **The REST API and the MCP server call the same service functions**, so web and Claude
  follow the same rules.

## Conflict rules

- Times are compared as UTC instants; requests carry an IANA time zone (default `Asia/Kolkata`).
- Overlap means `start1 < end2 and start2 < end1`, so back-to-back events (14:00–15:00 and 15:00–16:00) do not clash.
- On a clash the API returns **409** with every conflicting event (title, owner and time) and up to
  3 alternative slots. Alternatives have the same length, fall on the same day within 09:00–18:00
  in the requester's time zone, are never in the past, and are sorted nearest first (on a tie the
  later slot comes first).
- Check-then-write runs under a MongoDB lock per calendar, so two people can't both pass the check for the same slot.
- Edits send Google's etag (`If-Match`): if someone changed the event in the meantime, the edit is
  refused with "refresh and try again" instead of overwriting their change.
- Events created directly on calendar.google.com skip the check; the web app flags any overlaps among them with a ⚠.
- All-day events don't block timed bookings.

Example from the brief: Ashutosh holds 14:30–15:30 IST and another user asks for 14:00–15:00. The
answer names Ashutosh's event and offers 13:30, 13:00 and 15:30.

## API

All routes need the session cookie set by Google sign-in.

| Method | Path | Notes |
|---|---|---|
| GET | `/events?start=…&end=…` | ISO times with offsets. Each event has owner, colour and `overlaps` |
| POST | `/events` | `{title, start, end, timezone, description}`; a time without an offset is read in `timezone`. 201, or 409 with conflicts and suggestions |
| PATCH | `/events/{id}` | Any subset of fields. Moving only `start` keeps the duration. 409 on clash, 412 if changed meanwhile |
| DELETE | `/events/{id}` | 204 |
| GET | `/me`, `/users` | Profile, people and colours |
| POST | `/me/api-key` | Creates or replaces your MCP key (shown once) |
| GET | `/auth/login`, `/auth/callback`; POST `/auth/logout` | Google OAuth (offline access, `calendar.events` scope) |

MCP tools: `list_events(date, timezone, days)`, `create_event(title, start, end, timezone, description)`,
`update_event(event_id, …)`, `delete_event(event_id)`. A conflict is returned as
`{"status": "conflict", message, conflicts, suggestions}` so Claude can read it back and book the
option the user picks.

## Connect Claude

1. Sign in on the web app, open **Connect Claude** and click **Generate key**. Only a hash is
   stored; generating again revokes the old key.
2. **claude.ai or Claude Desktop custom connector:** Settings → Connectors → Add custom connector,
   then paste `https://teamcal-api.vercel.app/mcp?key=<your key>`.
   **Claude Desktop config file** (keeps the key in an env var):
   ```json
   { "mcpServers": { "team-calendar": {
       "command": "npx",
       "args": ["-y", "mcp-remote", "https://teamcal-api.vercel.app/mcp", "--header", "Authorization:${AUTH}"],
       "env": { "AUTH": "Bearer <your key>" } } } }
   ```
3. Upload the skill: zip `skill/shared-calendar/` and add it under Settings → Capabilities → Skills.
   ```powershell
   Compress-Archive -Path skill/shared-calendar -DestinationPath shared-calendar.zip -Force
   ```
4. Try it, typing or by voice: "Schedule a 1-hour design sync tomorrow at 3 PM", "Move it to 4:30",
   "Cancel my design sync".

## Run locally

Needs Python 3.12+ and Node 22.

```powershell
cd backend
py -3.13 -m venv .venv
.\.venv\Scripts\pip install -r requirements-dev.txt
vercel env pull .env.local          # or copy .env.example to .env.local and fill it in
.\.venv\Scripts\uvicorn app.main:app --env-file .env.local --port 8000
```

```powershell
cd frontend
npm install
npm run dev                          # proxies /api/* to http://127.0.0.1:8000 (override with BACKEND_URL)
```

Tests (in-memory Google fake plus mongomock, no network):

```powershell
cd backend
.\.venv\Scripts\python -m pytest tests -v
```

## Deploy (Vercel)

Two Vercel projects from this repo:

| Project | Root | Env vars |
|---|---|---|
| `teamcal-api` | `backend/` | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `SHARED_CALENDAR_ID`, `MONGODB_URI` (MongoDB Atlas integration), `SESSION_SECRET`, `TOKEN_ENC_KEY`, `FRONTEND_URL` |
| `teamcal-web` | `frontend/` | `BACKEND_URL`, `NEXT_PUBLIC_API_URL` (both the API URL) |

Google Cloud setup:
1. Enable the Calendar API.
2. In Google Auth Platform, set the audience to External (Testing) and add each user as a test user.
3. Add the scopes `openid`, `email`, `profile` and `calendar.events`.
4. Create a Web OAuth client with redirect URI `<web app>/api/auth/callback`.
5. Create a secondary calendar and share it with every user ("Make changes to events").

Secrets live only in Vercel env vars and git-ignored `.env.local` files; `.env.example` lists them.

## Repo layout

```
backend/   FastAPI app (app/main.py), conflict engine (app/conflicts.py), Google client,
           MongoDB access, MCP server (app/mcp_server.py), tests/
frontend/  Next.js app: calendar page, event dialog with conflict banner, /connect page
skill/     shared-calendar/SKILL.md for Claude
docs/      AI_REPORT.md (AI code evaluation and testing report)
```

## Demo script (split screen: Claude on the left, web app on the right)

1. Right: signed in as User A, week view. Left: "Book a design review tomorrow 2:30 to 3:30 PM."
   The event appears on the right within ~5 s, in User A's colour.
2. Right: sign in as User B, click New event, 2:00–3:00 PM tomorrow. The conflict banner names User A's
   "Design review". Click a suggestion and it is booked.
3. Left: "Schedule a client call tomorrow at 3 PM." Claude replies that it overlaps User A's event and
   lists numbered alternatives. Answer "the second one" and it is booked, and appears on the right.
4. Left: "Move my client call to 5 PM", then "Cancel it". The right side updates each time.
5. Show calendar.google.com with the same events.

## Known limits

- Testing-mode Google apps issue refresh tokens that expire after 7 days. Users then get a
  "sign in again" prompt (in the web app, and as a Claude tool error).
- Live updates come from polling every 5 s while the tab is visible, plus a refresh on focus and a
  Refresh button. There is no push channel.
- One write lock per calendar is plenty for a team. It would need sharding by day under heavy write load.
