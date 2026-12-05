"""MongoDB Atlas: users, event metadata, conflict logs, write lock."""
import functools
import hashlib
import os
import secrets
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError

PALETTE = ["#2563eb", "#db2777", "#059669", "#d97706", "#7c3aed", "#0891b2"]


def now() -> datetime:
    return datetime.now(timezone.utc)


@functools.cache
def db():
    d = MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=8000, tz_aware=True)[
        os.environ.get("MONGODB_DB", "shared_calendar")
    ]
    d.users.create_index("email", unique=True)
    d.users.create_index("api_key_hash", sparse=True)
    d.locks.create_index("expires_at", expireAfterSeconds=0)
    return d


# ---- users -------------------------------------------------------------------

def upsert_user(email: str, name: str, picture: str | None, refresh_token_enc: str | None) -> dict:
    users = db().users
    fields = {"name": name, "picture": picture, "updated_at": now()}
    if refresh_token_enc:
        fields["refresh_token_enc"] = refresh_token_enc
    on_insert = {"created_at": now()}
    if not users.find_one({"email": email}, {"_id": 1}):
        on_insert["color"] = PALETTE[users.count_documents({}) % len(PALETTE)]
    users.update_one({"email": email}, {"$set": fields, "$setOnInsert": on_insert}, upsert=True)
    return users.find_one({"email": email})


def get_user(email: str) -> dict | None:
    return db().users.find_one({"email": email})


def people() -> dict[str, dict]:
    return {u["email"]: u for u in db().users.find({}, {"email": 1, "name": 1, "color": 1, "picture": 1, "_id": 0})}


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_api_key(email: str) -> str:
    key = "sc_" + secrets.token_urlsafe(32)
    db().users.update_one({"email": email}, {"$set": {"api_key_hash": _hash(key), "api_key_created_at": now()}})
    return key  # only the hash is stored; the key is shown to the user once


def user_by_api_key(key: str) -> dict | None:
    return db().users.find_one({"api_key_hash": _hash(key)}) if key else None


# ---- audit -------------------------------------------------------------------

def record_event(event_id: str, actor: str, source: str, action: str, snapshot: dict) -> None:
    db().events_meta.update_one(
        {"_id": event_id},
        {
            "$set": {"last_action": action, "last_actor": actor, "last_source": source, "updated_at": now(), **snapshot},
            "$setOnInsert": {"created_by": actor, "created_via": source, "created_at": now()},
            "$push": {"history": {"action": action, "actor": actor, "source": source, "at": now()}},
        },
        upsert=True,
    )


def log_conflict(doc: dict) -> None:
    db().conflict_logs.insert_one({**doc, "at": now()})


# ---- write lock --------------------------------------------------------------

@contextmanager
def calendar_lock(name: str, ttl: float = 60, wait: float = 8):
    """Serialises check-then-write so two users can't both pass the conflict
    check for the same slot at the same moment.
    ttl must outlast the work done under the lock (token refresh + list + write, 15s HTTP timeout each),
    or a slow holder's lock is treated as stale and a second writer gets in.
    ponytail: one lock per calendar (fine for a team calendar); shard by day if write volume grows."""
    token, deadline = uuid.uuid4().hex, time.monotonic() + wait
    while True:
        try:
            db().locks.insert_one({"_id": name, "token": token, "expires_at": now() + timedelta(seconds=ttl)})
            break
        except DuplicateKeyError:
            # Mongo's TTL monitor only sweeps every ~60s, so clear a stale lock ourselves.
            db().locks.delete_one({"_id": name, "expires_at": {"$lt": now()}})
            if time.monotonic() > deadline:
                raise TimeoutError("The calendar is busy with another booking, try again.")
            time.sleep(0.2)
    try:
        yield
    finally:
        db().locks.delete_one({"_id": name, "token": token})
