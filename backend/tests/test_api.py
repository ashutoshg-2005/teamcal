"""API + MCP integration tests against an in-memory Google Calendar and mongomock."""
import json
import os
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet

os.environ.update(
    SESSION_SECRET="test-secret", SHARED_CALENDAR_ID="team@group.calendar.google.com",
    TOKEN_ENC_KEY=Fernet.generate_key().decode(), FRONTEND_URL="http://localhost:3000",
    MONGODB_URI="mongodb://unused", GOOGLE_CLIENT_ID="cid", GOOGLE_CLIENT_SECRET="csecret",
)

import httpx  # noqa: E402
import mongomock  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db, google, main  # noqa: E402

A, B = "usera@gmail.com", "userb@gmail.com"
DAY = "2026-12-10"


@pytest.fixture
def env(monkeypatch):
    mdb = mongomock.MongoClient(tz_aware=True)["t"]
    mdb.users.create_index("email", unique=True)
    monkeypatch.setattr(db, "db", lambda: mdb)
    store: dict[str, dict] = {}

    def when(g, k):
        return datetime.fromisoformat(g[k]["dateTime"])

    def not_found():
        req = httpx.Request("GET", "https://x")
        return httpx.HTTPStatusError("not found", request=req, response=httpx.Response(404, request=req))

    def insert(user, body):
        gid = f"ev{len(store) + 1}"
        store[gid] = {"id": gid, "status": "confirmed", "creator": {"email": user["email"]}, "etag": '"1"', **body}
        return store[gid]

    def get(user, gid):
        if gid not in store:
            raise not_found()
        return dict(store[gid])

    def patch(user, gid, body, etag=None):
        cur = get(user, gid)
        if etag and etag != cur["etag"]:
            req = httpx.Request("PATCH", "https://x")
            raise httpx.HTTPStatusError("precondition", request=req, response=httpx.Response(412, request=req))
        # top-level fields replaced, like Google's PATCH; every write bumps the etag
        store[gid] = {**cur, **body, "etag": f'"{int(cur["etag"].strip(chr(34))) + 1}"'}
        return store[gid]

    def delete(user, gid):
        get(user, gid)
        del store[gid]

    def list_(user, tmin, tmax):
        return [g for g in store.values() if when(g, "start") < tmax and when(g, "end") > tmin]

    for name, fn in dict(insert_event=insert, get_event=get, patch_event=patch, delete_event=delete,
                         list_events=list_).items():
        monkeypatch.setattr(google, name, fn)

    who = {}
    monkeypatch.setattr(google, "exchange_code", lambda code, uri: {
        "access_token": code, "refresh_token": "r-" + code, "scope": f"openid email {google.CAL_SCOPE}"})
    monkeypatch.setattr(google, "userinfo", lambda tok: who[tok])

    def login(email, name):
        c = TestClient(main.app)
        r = c.get("/auth/login", follow_redirects=False)
        state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
        who[email] = {"email": email, "name": name}
        r = c.get(f"/auth/callback?code={email}&state={state}", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == "http://localhost:3000/"
        return c

    return {"login": login, "store": store, "db": mdb}


def book(c, title, start, end, tz="Asia/Kolkata"):
    return c.post("/events", json={"title": title, "start": f"{DAY}T{start}", "end": f"{DAY}T{end}", "timezone": tz})


def test_requires_login(env):
    assert TestClient(main.app).get("/events?start=2026-12-10T00:00Z&end=2026-12-11T00:00Z").status_code == 401


def test_login_stores_encrypted_refresh_token(env):
    c = env["login"](A, "User A")
    assert c.get("/me").json()["email"] == A
    u = env["db"].users.find_one({"email": A})
    assert f"r-{A}" not in u["refresh_token_enc"] and google.decrypt(u["refresh_token_enc"]) == f"r-{A}"


def test_bad_oauth_state_rejected(env):
    c = TestClient(main.app)
    c.get("/auth/login", follow_redirects=False)
    r = c.get("/auth/callback?code=x&state=forged", follow_redirects=False)
    assert "state_mismatch" in r.headers["location"]


def test_cross_user_conflict_returns_owner_and_suggestions(env):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    assert book(a, "Architecture review", "14:30", "15:30").status_code == 201

    r = book(b, "Design sync", "14:00", "15:00")
    assert r.status_code == 409
    j = r.json()
    assert j["conflicts"][0]["owner_email"] == A and j["conflicts"][0]["owner_name"] == "User A"
    assert "2:30 PM – 3:30 PM IST" in j["detail"]
    assert len(j["suggestions"]) >= 2
    assert env["db"].conflict_logs.count_documents({"user": B}) == 1

    # one-click suggestion books fine
    s = j["suggestions"][0]
    r = b.post("/events", json={"title": "Design sync", "start": s["start"], "end": s["end"], "timezone": "Asia/Kolkata"})
    assert r.status_code == 201


def test_back_to_back_and_utc_input(env):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    book(a, "A", "14:30", "15:30")
    assert book(b, "B", "15:30", "16:30").status_code == 201
    # 09:30-10:00 UTC == 15:00-15:30 IST -> overlaps A
    r = b.post("/events", json={"title": "x", "start": f"{DAY}T09:30:00Z", "end": f"{DAY}T10:00:00Z", "timezone": "UTC"})
    assert r.status_code == 409


def test_list_shows_owner_color_and_external_overlap(env):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    book(a, "A", "10:00", "11:00")
    # Simulate an overlapping event created directly in calendar.google.com (bypasses our check)
    env["store"]["ext"] = {"id": "ext", "summary": "External", "creator": {"email": B},
                           "start": {"dateTime": f"{DAY}T10:30:00+05:30"}, "end": {"dateTime": f"{DAY}T11:30:00+05:30"}}
    evs = b.get("/events", params={"start": f"{DAY}T00:00:00+05:30", "end": f"{DAY}T23:59:00+05:30"}).json()
    by_id = {e["id"]: e for e in evs}
    assert by_id["ev1"]["owner_email"] == A and by_id["ev1"]["color"].startswith("#")
    assert by_id["ext"]["owner_name"] == "User B"
    assert by_id["ev1"]["overlaps"] == ["ext"]


def test_edit_excludes_self_keeps_duration_and_owner(env):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    eid = book(a, "Review", "14:00", "15:00").json()["id"]
    r = a.patch(f"/events/{eid}", json={"start": f"{DAY}T14:30"})  # overlaps its old self only
    assert r.status_code == 200
    assert r.json()["end"].startswith(f"{DAY}T15:30")
    # B edits A's event title: still A's event
    r = b.patch(f"/events/{eid}", json={"title": "Review v2"})
    assert r.json()["owner_email"] == A
    bid = book(b, "Mine", "16:00", "17:00").json()["id"]
    r = b.patch(f"/events/{bid}", json={"start": f"{DAY}T15:00", "end": f"{DAY}T16:00"})
    assert r.status_code == 409 and r.json()["conflicts"][0]["id"] == eid


def test_concurrent_edit_is_not_lost(env, monkeypatch):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    eid = book(a, "Review", "14:00", "15:00").json()["id"]
    stale = dict(env["store"][eid])  # A reads the event...
    assert b.patch(f"/events/{eid}", json={"title": "Moved by B"}).status_code == 200  # ...B saves first
    monkeypatch.setattr(google, "get_event", lambda user, gid: stale)  # A's request still holds the old copy
    r = a.patch(f"/events/{eid}", json={"title": "Renamed by A"})
    assert r.status_code == 412
    assert env["store"][eid]["summary"] == "Moved by B"


def test_delete_then_404(env):
    a = env["login"](A, "User A")
    eid = book(a, "Temp", "09:00", "10:00").json()["id"]
    assert a.delete(f"/events/{eid}").status_code == 204
    assert a.delete(f"/events/{eid}").status_code == 404
    meta = env["db"].events_meta.find_one({"_id": eid})
    assert [h["action"] for h in meta["history"]] == ["created", "deleted"]


def test_validation(env):
    a = env["login"](A, "User A")
    assert book(a, "Backwards", "15:00", "14:00").status_code == 422
    assert book(a, "Bad tz", "15:00", "16:00", tz="Mars/Base").status_code == 422


# ---- MCP ---------------------------------------------------------------------

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def rpc(c, method, params=None, key=None, via="header"):
    headers = dict(MCP_HEADERS)
    url = "/mcp"
    if key and via == "header":
        headers["Authorization"] = f"Bearer {key}"
    elif key:
        url += f"?key={key}"
    return c.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def tool(c, key, name, args, via="header"):
    r = rpc(c, "tools/call", {"name": name, "arguments": args}, key, via)
    assert r.status_code == 200, r.text
    return json.loads(r.json()["result"]["content"][0]["text"])


def test_mcp_rejects_missing_or_bad_key(env):
    c = TestClient(main.app)
    assert rpc(c, "tools/list").status_code == 401
    assert rpc(c, "tools/list", key="sc_wrong").status_code == 401


def test_mcp_conflict_flow_and_attribution(env):
    a, b = env["login"](A, "User A"), env["login"](B, "User B")
    key_a = a.post("/me/api-key").json()["api_key"]
    key_b = b.post("/me/api-key").json()["api_key"]
    c = TestClient(main.app)

    init = rpc(c, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "1"}}, key_a)
    assert init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "shared-calendar"
    names = {t["name"] for t in rpc(c, "tools/list", key=key_a).json()["result"]["tools"]}
    assert names == {"list_events", "create_event", "update_event", "delete_event"}

    booked = tool(c, key_a, "create_event", {"title": "Architecture review", "start": f"{DAY}T14:30", "end": f"{DAY}T15:30"})
    assert booked["status"] == "booked" and booked["event"]["owner_email"] == A

    # B (key in URL, like a claude.ai connector) hits A's slot
    clash = tool(c, key_b, "create_event", {"title": "Design sync", "start": f"{DAY}T14:00", "end": f"{DAY}T15:00"}, via="query")
    assert clash["status"] == "conflict" and "User A" in clash["message"] and len(clash["suggestions"]) >= 2
    pick = clash["suggestions"][1]
    ok = tool(c, key_b, "create_event", {"title": "Design sync", "start": pick["start"], "end": pick["end"]})
    assert ok["status"] == "booked" and ok["event"]["owner_email"] == B

    listed = tool(c, key_b, "list_events", {"date": DAY})
    assert {e["title"] for e in listed["events"]} == {"Architecture review", "Design sync"}
    assert [e["mine"] for e in listed["events"] if e["title"] == "Design sync"] == [True]

    moved = tool(c, key_a, "update_event", {"event_id": booked["event"]["id"], "start": f"{DAY}T16:30"})
    assert moved["status"] == "updated" and "4:30 PM – 5:30 PM" in moved["event"]["label"]
    gone = tool(c, key_a, "delete_event", {"event_id": booked["event"]["id"]})
    assert gone["status"] == "deleted"
    assert tool(c, key_a, "delete_event", {"event_id": booked["event"]["id"]})["status"] == "error"
