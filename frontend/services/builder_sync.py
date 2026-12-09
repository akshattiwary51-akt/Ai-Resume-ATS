"""Autosave, outbox and offline-recovery engine for the Resume Builder screen.

No Streamlit imports: it takes a `call(method, path, **kwargs) -> dict` function, so it is unit-tested
without a browser or a backend.

Every change that has not reached the server is an operation in `sync["outbox"]` (create, update or delete)
with an operation id, base revision, attempt count and last error. Consecutive edits are merged into one
pending operation, so the outbox never grows with typing. Operations are idempotent: a create retried after
a lost response finds the draft by its client key; an update whose answer was lost is recognised because the
server copy already equals what was sent. Nothing is discarded on failure.

Statuses: New resume, Unsaved changes, Saving..., Saved, Offline changes pending, Save failed,
Recovering draft. A revision conflict is kept in `conflict` and shown as Save failed with a choice."""
import copy
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import requests

from frontend.services.builder_model import digest

DEBOUNCE_SECONDS = 2.0
MAX_BACKOFF = 60
MAX_ATTEMPTS = 8                  # automatic tries per operation; after that the user presses Retry
RECORD_VERSION = 1


def _iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def fingerprint(data, name) -> str:
    return digest({"d": data, "n": name})


def new_sync(name: str = "Untitled resume", base_version_id: Optional[str] = None) -> Dict[str, Any]:
    return {"draft_id": None, "revision": None, "name": name, "client_key": uuid.uuid4().hex,
            "base_version_id": base_version_id, "saved": None, "seen": None, "changed_at": 0.0,
            "status": "New resume", "message": "", "conflict": None, "saved_at": None, "synced_at": None,
            "outbox": [], "local_revision": 0, "deleted": False}


def from_draft(draft: Dict[str, Any]) -> Dict[str, Any]:
    """Sync state for a draft that already exists on the server (whose data is `draft['data']`)."""
    sync = new_sync(draft["name"], draft.get("base_version_id"))
    sync.update(draft_id=draft["id"], revision=draft["revision"], status="Saved",
                saved=fingerprint(draft["data"], draft["name"]), saved_at=draft.get("last_autosave_at"))
    return sync


def is_dirty(sync, data, name) -> bool:
    return fingerprint(data, name) != sync["saved"]


def pending(sync) -> int:
    return len(sync["outbox"])


# --------------------------------------------------------------------------------------- queueing

def _queue(sync, data, name, fp: str, now: float) -> None:
    box = sync["outbox"]
    tail = box[-1] if box else None
    if fp == sync["saved"] and not (tail and tail["type"] == "delete"):
        # Content is back to what the server has: nothing to send.
        sync["outbox"] = [op for op in box if op["type"] not in ("create", "update")]
        return
    if tail and tail["type"] in ("create", "update"):
        tail.update(data=copy.deepcopy(data), name=name, fp=fp, attempts=0, last_error="", next_try_at=0.0,
                    status="pending", updated_at=_iso())
        return
    if tail and tail["type"] == "delete":
        return
    box.append({"op_id": uuid.uuid4().hex, "type": "update" if sync["draft_id"] else "create",
                "draft_id": sync["draft_id"], "client_key": sync["client_key"], "base_revision": sync["revision"],
                "name": name, "data": copy.deepcopy(data), "fp": fp, "attempts": 0, "last_error": "",
                "next_try_at": 0.0, "status": "pending", "created_at": _iso(), "updated_at": _iso()})


def enqueue_delete(sync) -> None:
    """Delete the server draft (once it is reachable). Pending creates/updates are dropped: they would be pointless."""
    sync["outbox"] = [{"op_id": uuid.uuid4().hex, "type": "delete", "draft_id": sync["draft_id"],
                       "client_key": sync["client_key"], "attempts": 0, "last_error": "", "next_try_at": 0.0,
                       "status": "pending", "created_at": _iso(), "updated_at": _iso()}]
    if sync["draft_id"] is None:                    # never reached the server: nothing to delete there
        sync["outbox"] = []
        sync["deleted"] = True


def observe(sync, data, name, now: float) -> None:
    """Call on every render, after the widgets have written their values."""
    current = fingerprint(data, name)
    if current != sync["seen"]:
        sync["seen"], sync["changed_at"] = current, now
        sync["local_revision"] += 1
        if sync["status"] in ("Saved", "New resume", "Save failed") and current != sync["saved"] and not sync["conflict"]:
            sync["status"], sync["message"] = "Unsaved changes", ""
        if sync["conflict"] is None:
            _queue(sync, data, name, current, now)
    if current == sync["saved"] and not sync["conflict"] and sync["draft_id"] and sync["status"] != "Saving..." \
            and not sync["outbox"]:
        sync["status"], sync["message"] = "Saved", ""


# --------------------------------------------------------------------------------------- sending

def _backoff(op, now: float) -> float:
    return now + min(MAX_BACKOFF, 2 ** (op["attempts"] + 1))


def _fail(sync, op, status: str, message: str, now: float, retry: bool = True, refuse: bool = False) -> None:
    op["attempts"] += 1
    op["last_error"] = message
    sync.update(status=status, message=message)
    if refuse:
        op["status"] = "refused"                         # the server will not take this content as it is
    elif retry and op["attempts"] < MAX_ATTEMPTS:
        op["next_try_at"] = _backoff(op, now)
    else:
        op["status"] = "stalled"
        sync.update(status="Save failed", message=message + " Automatic retries stopped; press Retry.")


def _detail(exc: requests.HTTPError):
    try:
        return exc.response.json().get("detail")
    except Exception:
        return None


def _finish(sync, op, draft: Dict[str, Any], now: float) -> None:
    sync["outbox"].remove(op)
    sync.update(draft_id=draft["id"], revision=draft["revision"], saved=op["fp"], status="Saved", message="",
                saved_at=draft.get("last_autosave_at"), synced_at=_iso())
    for later in sync["outbox"]:
        later["draft_id"], later["base_revision"] = draft["id"], draft["revision"]
        if later["type"] == "create":
            later["type"] = "update"


def _send_create(sync, op, call, now: float) -> bool:
    draft = call("POST", "drafts", json={"data": op["data"], "name": op["name"], "client_key": op["client_key"]})
    if draft.get("created") is False and fingerprint(draft["data"], draft["name"]) != op["fp"]:
        # An earlier attempt created it and the reply was lost; our newer content still has to be sent.
        sync.update(draft_id=draft["id"], revision=draft["revision"])
        op.update(type="update", draft_id=draft["id"], base_revision=draft["revision"])
        return False
    _finish(sync, op, draft, now)
    return True


def _send_update(sync, op, call, now: float) -> bool:
    try:
        draft = call("PATCH", f"drafts/{op['draft_id']}",
                     json={"revision": sync["revision"], "data": op["data"], "name": op["name"]})
    except requests.HTTPError as exc:
        detail = _detail(exc)
        if exc.response is not None and exc.response.status_code == 409 and isinstance(detail, dict) \
                and detail.get("code") == "revision_conflict":
            server = call("GET", f"drafts/{op['draft_id']}")        # was our own write applied already?
            if fingerprint(server["data"], server["name"]) == op["fp"]:
                _finish(sync, op, server, now)
                return True
        raise
    _finish(sync, op, draft, now)
    return True


def _send_delete(sync, op, call, now: float) -> bool:
    try:
        call("DELETE", f"drafts/{op['draft_id']}")
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 404:       # already gone counts as done
            raise
    sync["outbox"].remove(op)
    sync.update(deleted=True, status="Saved", message="", synced_at=_iso())
    return True


def tick(sync, data, name, call: Callable[..., Dict[str, Any]], now: float, debounce: float = DEBOUNCE_SECONDS) -> bool:
    """Queue any new change, then send the oldest operation if typing has paused. True if one was sent."""
    current = fingerprint(data, name)
    if sync["conflict"] is None and not sync.get("deleted") and (not sync["outbox"] or
            (sync["outbox"][-1]["type"] != "delete" and sync["outbox"][-1]["fp"] != current)) \
            and current != sync["saved"]:
        _queue(sync, data, name, current, now)
    if sync["conflict"] or not sync["outbox"]:
        return False
    op = sync["outbox"][0]
    if op["status"] in ("refused", "stalled") or now < op["next_try_at"]:
        return False
    if op["type"] != "delete" and now - sync["changed_at"] < debounce:
        return False
    sync["status"] = "Saving..."
    try:
        sender = {"create": _send_create, "update": _send_update, "delete": _send_delete}[op["type"]]
        sent = sender(sync, op, call, now)
    except (requests.ConnectionError, requests.Timeout):
        _fail(sync, op, "Offline changes pending", "Your changes are kept on this device and will be saved when "
              "the connection returns.", now)
        return False
    except requests.HTTPError as exc:
        _handle_http(sync, op, exc, now)
        return False
    if op["type"] != "delete" and fingerprint(data, name) != sync["saved"] and sync["status"] == "Saved":
        sync["status"] = "Unsaved changes"                # typed while the request was in flight
    return sent


def _handle_http(sync, op, exc, now: float) -> None:
    code = exc.response.status_code if exc.response is not None else 0
    detail = _detail(exc)
    text = detail.get("message") if isinstance(detail, dict) else (detail if isinstance(detail, str) else "")
    if code == 409 and isinstance(detail, dict) and detail.get("code") == "revision_conflict":
        sync.update(conflict=detail.get("current_revision"), status="Save failed",
                    message="This draft was changed somewhere else (another tab or device).")
        op["status"] = "conflict"
    elif code == 404 and op["type"] == "update":
        sync.update(status="Save failed", message="This draft no longer exists on the server.", conflict=-1)
        op["status"] = "conflict"
    elif code in (401, 403):
        _fail(sync, op, "Save failed", "Your session has expired. Sign in again; your changes are kept.", now,
              refuse=True)
    elif code == 429:
        _fail(sync, op, "Offline changes pending", "Saving too fast. Retrying shortly.", now)
    elif code == 413:
        _fail(sync, op, "Save failed", "This resume is too large to save. Remove some content.", now, refuse=True)
    elif code >= 500 or code == 0:
        _fail(sync, op, "Save failed", text or "The server could not save right now. Retrying.", now)
    else:
        _fail(sync, op, "Save failed", text or "The draft could not be saved.", now, refuse=True)


def retry_now(sync) -> None:
    """The user pressed Retry: clear back-off and the stalled/refused marks, keep every change."""
    for op in sync["outbox"]:
        if op["status"] in ("stalled", "refused"):
            op.update(status="pending", attempts=0, next_try_at=0.0)
    sync["changed_at"] = 0.0
    if sync["status"] == "Save failed" and not sync["conflict"]:
        sync["status"], sync["message"] = "Unsaved changes", ""


# --------------------------------------------------------------------------------------- conflicts

def keep_mine(sync, server_revision: Optional[int] = None) -> None:
    """Resolve a conflict by overwriting the server copy with what is on screen."""
    revision = server_revision if server_revision not in (None, -1) else sync["conflict"]
    for op in sync["outbox"]:
        if op["status"] == "conflict":
            op.update(status="pending", attempts=0, next_try_at=0.0)
    sync.update(revision=revision, conflict=None, status="Unsaved changes", message="")
    sync["changed_at"] = 0.0


def recreate(sync) -> None:
    """The server copy was deleted: send what is on screen as a brand-new draft (new client key)."""
    sync.update(draft_id=None, revision=None, conflict=None, client_key=uuid.uuid4().hex, saved=None,
                status="Unsaved changes", message="")
    sync["outbox"] = []
    sync["seen"] = None                                   # forces the next observe() to queue a create


def resolve_with(sync, data, name, server_draft: Dict[str, Any]) -> None:
    """After the user picked a merge: the merged content becomes a pending update on the server's revision."""
    sync.update(revision=server_draft["revision"], conflict=None, saved=fingerprint(server_draft["data"],
                server_draft["name"]), status="Unsaved changes", message="", outbox=[], seen=None)
    sync["changed_at"] = 0.0


# --------------------------------------------------------------------------------------- local records

def to_record(sync, data, name, retention_days: int = 7) -> Dict[str, Any]:
    """Everything needed to continue after the tab was closed. No tokens or keys: the sign-in is not stored."""
    fp = fingerprint(data, name)
    ops = []
    for op in sync["outbox"]:
        slim = {k: v for k, v in op.items() if k != "data"}
        if op["type"] != "delete":
            if op["fp"] == fp:
                slim["data_is_current"] = True
            else:
                slim["data"] = op["data"]
        ops.append(slim)
    pending_changes = bool(sync["outbox"]) or fp != sync["saved"]
    return {"v": RECORD_VERSION, "local_id": sync["client_key"], "draft_id": sync["draft_id"],
            "client_key": sync["client_key"], "base_version_id": sync["base_version_id"], "name": name,
            "data": data, "server_revision": sync["revision"], "local_revision": sync["local_revision"],
            "saved": sync["saved"], "status": sync["status"], "message": sync["message"], "conflict": sync["conflict"],
            "outbox": ops, "dirty": pending_changes, "updated_at": _iso(), "synced_at": sync["synced_at"],
            "retention_days": retention_days}


def from_record(record: Dict[str, Any]):
    """(sync, data, name) rebuilt from a stored record. Raises ValueError for a record it cannot understand."""
    if record.get("v") != RECORD_VERSION or "data" not in record or "client_key" not in record:
        raise ValueError("Unrecognised local draft")
    data, name = record["data"], record["name"]
    sync = new_sync(name, record.get("base_version_id"))
    sync.update(draft_id=record.get("draft_id"), revision=record.get("server_revision"),
                client_key=record["client_key"], saved=record.get("saved"), local_revision=record.get("local_revision", 0),
                conflict=record.get("conflict"), synced_at=record.get("synced_at"), status="Recovering draft",
                message="")
    fp = fingerprint(data, name)
    for op in record.get("outbox", []):
        op = dict(op)
        if op.pop("data_is_current", False):
            op["data"] = copy.deepcopy(data)
        op.update(next_try_at=0.0, status="conflict" if sync["conflict"] else "pending")
        sync["outbox"].append(op)
    if fp != sync["saved"] and not any(o["type"] in ("create", "update") for o in sync["outbox"]) \
            and sync["conflict"] is None:
        sync["seen"] = None                               # observe() will queue what the server does not have
    else:
        sync["seen"] = fp
    sync["changed_at"] = 0.0
    return sync, data, name
