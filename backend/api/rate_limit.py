"""Per-user request limits for expensive endpoints.

Sliding one-minute window held in memory: counters reset on restart and each
server process counts separately.
"""
import math
import os
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException

from backend.api.auth import get_current_user

WINDOW_SECONDS = 60.0
# bucket: (environment variable, default requests per minute). 0 turns a limit off.
LIMITS = {"ai": ("RATE_LIMIT_AI", 20), "heavy": ("RATE_LIMIT_HEAVY", 30),
          "autosave": ("RATE_LIMIT_AUTOSAVE", 120)}

_hits = {}
_lock = threading.Lock()
_clock = time.monotonic


def reset() -> None:
    with _lock:
        _hits.clear()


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
