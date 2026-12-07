"""Autosave state machine for the Resume Builder screen. No Streamlit imports: it takes a `call`
function (method, path, **kwargs) -> dict, so it is unit-tested without a browser or a backend.

Statuses: New resume, Unsaved changes, Saving..., Saved, Offline changes pending, Save failed,
Recovering draft. A revision conflict is kept in `conflict` and shown as Save failed with a choice."""
import uuid
from typing import Any, Callable, Dict, Optional

import requests

from frontend.services.builder_model import digest

DEBOUNCE_SECONDS = 2.0
MAX_BACKOFF = 60


def new_sync(name: str = "Untitled resume", base_version_id: Optional[str] = None) -> Dict[str, Any]:
    return {"draft_id": None, "revision": None, "name": name, "client_key": uuid.uuid4().hex,
            "base_version_id": base_version_id, "saved": None, "seen": None, "changed_at": 0.0,
            "status": "New resume", "message": "", "retry_at": 0.0, "fails": 0, "blocked": None,
            "conflict": None, "saved_at": None}


def from_draft(draft: Dict[str, Any]) -> Dict[str, Any]:
    """Sync state for a draft that already exists on the server (and whose data is `draft['data']`)."""
    sync = new_sync(draft["name"], draft.get("base_version_id"))
    sync.update(draft_id=draft["id"], revision=draft["revision"], status="Saved",
                saved=digest({"d": draft["data"], "n": draft["name"]}), saved_at=draft.get("last_autosave_at"))
    return sync


def _fingerprint(data, name) -> str:
    return digest({"d": data, "n": name})


def is_dirty(sync, data, name) -> bool:
    return _fingerprint(data, name) != sync["saved"]


def observe(sync, data, name, now: float) -> None:
    """Call on every render. Remembers when the content last changed, for the debounce."""
    current = _fingerprint(data, name)
    if current != sync["seen"]:
        sync["seen"], sync["changed_at"] = current, now
        if sync["status"] in ("Saved", "New resume", "Save failed") and current != sync["saved"] and not sync["conflict"]:
            sync["status"] = "Unsaved changes"
            sync["message"] = ""
    if current == sync["saved"] and not sync["conflict"] and sync["draft_id"] and sync["status"] != "Saving...":
        sync["status"] = "Saved"


def _fail(sync, status, message, retry_in=None, block=None):
    sync.update(status=status, message=message, blocked=block)
    if retry_in is not None:
        sync["fails"] += 1
        sync["retry_at"] = retry_in


def tick(sync, data, name, call: Callable[..., Dict[str, Any]], now: float, debounce: float = DEBOUNCE_SECONDS) -> bool:
    """Save if there is something to save and typing has paused. Returns True if a save happened."""
    current = _fingerprint(data, name)
    if current == sync["saved"] or sync["conflict"]:
        return False
    if sync["blocked"] == current:                      # the server refused exactly this; wait for an edit
        return False
    if now - sync["changed_at"] < debounce or now < sync["retry_at"]:
        return False
    sync["status"] = "Saving..."
    try:
        if sync["draft_id"] is None:
            draft = call("POST", "drafts", json={"data": data, "name": name, "client_key": sync["client_key"]})
        else:
            draft = call("PATCH", f"drafts/{sync['draft_id']}",
                         json={"revision": sync["revision"], "data": data, "name": name})
    except (requests.ConnectionError, requests.Timeout):
        _fail(sync, "Offline changes pending", "Your changes are kept here and will be saved when the "
              "connection returns. Do not close this tab.", retry_in=now + min(MAX_BACKOFF, 2 ** (sync["fails"] + 1)))
        return False
    except requests.HTTPError as exc:
        _handle_http(sync, exc, current, now)
        return False
    sync.update(draft_id=draft["id"], revision=draft["revision"], saved=current, status="Saved", message="",
                fails=0, retry_at=0.0, blocked=None, saved_at=draft.get("last_autosave_at"))
    if _fingerprint(data, name) != current:             # cannot happen in one thread, but never mark newer text saved
        sync["status"] = "Unsaved changes"
    return True


def _detail(exc: requests.HTTPError):
    try:
        return exc.response.json().get("detail")
    except Exception:
        return None


def _handle_http(sync, exc, current, now):
    code = exc.response.status_code if exc.response is not None else 0
    detail = _detail(exc)
    if code == 409 and isinstance(detail, dict) and detail.get("code") == "revision_conflict":
        sync.update(conflict=detail.get("current_revision"), status="Save failed",
                    message="This draft was changed somewhere else (another tab or device).")
    elif code in (401, 403):
        _fail(sync, "Save failed", "Your session has expired. Sign in again; your changes are still on this page.",
              block=current)
    elif code == 429:
        _fail(sync, "Offline changes pending", "Saving too fast. Retrying shortly.", retry_in=now + 10)
    elif code == 413:
        _fail(sync, "Save failed", "This resume is too large to save. Remove some content.", block=current)
    elif code >= 500 or code == 0:
        text = detail.get("message") if isinstance(detail, dict) else None
        _fail(sync, "Save failed", text or "The server could not save right now. Retrying.",
              retry_in=now + min(MAX_BACKOFF, 2 ** (sync["fails"] + 1)))
    else:
        text = detail.get("message") if isinstance(detail, dict) else (detail if isinstance(detail, str) else "")
        _fail(sync, "Save failed", text or "The draft could not be saved.", block=current)


def keep_mine(sync) -> None:
    """Resolve a conflict by overwriting the server copy with what is on screen."""
    sync.update(revision=sync["conflict"], conflict=None, status="Unsaved changes", message="", retry_at=0.0, blocked=None)
