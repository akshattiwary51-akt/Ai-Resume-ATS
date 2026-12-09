"""Per-user request limits for expensive endpoints.

Sliding one-minute window. By default it is held in memory: counters reset on restart and each
server process counts separately. Set RATE_LIMIT_STORE=sqlite:<path> to share the counters between
several server processes on the same machine (workers). Counting across several machines needs a
network store such as Redis, which is not built in.
"""
import math
import os
import sqlite3
import logging
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException

from backend.api.auth import get_current_user

logger = logging.getLogger("ats_resume_scorer")

WINDOW_SECONDS = 60.0
# bucket: (environment variable, default requests per minute). 0 turns a limit off.
LIMITS = {"ai": ("RATE_LIMIT_AI", 20), "heavy": ("RATE_LIMIT_HEAVY", 30),
          "autosave": ("RATE_LIMIT_AUTOSAVE", 120)}

_hits = {}
_lock = threading.Lock()
_clock = time.time   # wall clock so that several processes agree on 'now'


def _sqlite_path():
    value = os.getenv("RATE_LIMIT_STORE", "").strip()
    return value[len("sqlite:"):] if value.startswith("sqlite:") and len(value) > 7 else None


def _connect(path):
    conn = sqlite3.connect(path, timeout=5, isolation_level=None)
    conn.execute("create table if not exists hits (bucket text, user_id text, ts real)")
    conn.execute("create index if not exists hits_idx on hits (bucket, user_id, ts)")
    return conn


def _check_shared(path, bucket, user_id, allowed, now):
    """Returns seconds to wait, or 0 when the request is allowed (and recorded)."""
    conn = None
    try:
        conn = _connect(path)
        conn.execute("begin immediate")
        conn.execute("delete from hits where ts <= ?", (now - WINDOW_SECONDS,))
        rows = conn.execute("select ts from hits where bucket=? and user_id=? order by ts",
                            (bucket, user_id)).fetchall()
        if len(rows) >= allowed:
            conn.execute("rollback")
            return max(1, math.ceil(WINDOW_SECONDS - (now - rows[0][0])))
        conn.execute("insert into hits values (?,?,?)", (bucket, user_id, now))
        conn.execute("commit")
        return 0
    except sqlite3.Error:
        try:
            conn.execute("rollback")
        except (sqlite3.Error, AttributeError):
            pass
        logger.warning("Shared rate-limit store failed; request allowed")
        return 0   # a broken limiter must not take the API down
    finally:
        if conn is not None:
            conn.close()


def reset() -> None:
    with _lock:
        _hits.clear()
    path = _sqlite_path()
    if path and os.path.exists(path):
        conn = _connect(path)
        conn.execute("delete from hits")
        conn.close()


def _allowed(bucket: str) -> int:
    name, default = LIMITS[bucket]
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def limit(bucket: str):
    """Route dependency. Authentication runs first, so limits are per signed-in user."""
    def check(user_id: str = Depends(get_current_user)) -> None:
        allowed = _allowed(bucket)
        if allowed <= 0:
            return
        now = _clock()
        shared = _sqlite_path()
        if shared:
            wait = _check_shared(shared, bucket, user_id, allowed, now)
            if wait:
                raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                    detail=f"Too many requests. Try again in {wait} seconds.")
            return
        with _lock:
            hits = _hits.setdefault((bucket, user_id), deque())
            while hits and now - hits[0] >= WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= allowed:          # rejected requests are not counted
                wait = max(1, math.ceil(WINDOW_SECONDS - (now - hits[0])))
                raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                    detail=f"Too many requests. Try again in {wait} seconds.")
            hits.append(now)

    return Depends(check)
