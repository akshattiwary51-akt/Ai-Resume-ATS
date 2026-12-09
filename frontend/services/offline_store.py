"""Python side of the browser-local draft store (see frontend/components/offline_store/index.html).

Commands are queued in the session and sent one per run; the browser answers each once, which re-runs the
page and lets the next one go. `put`s for the same draft are merged, so typing never builds a backlog.
Only draft content and sync state are stored. Never pass tokens or keys to this module."""
import hashlib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
import uuid

_COMPONENT_DIR = Path(__file__).resolve().parents[1] / "components" / "offline_store"
RETENTION_CHOICES = {0: "Delete right after it is synchronised", 1: "1 day", 7: "7 days", 30: "30 days"}
DEFAULT_RETENTION = 7


def user_key(user_id: str) -> str:
    """A stable, non-reversible folder name for one person's local drafts."""
    return hashlib.sha256(("resume-builder:" + (user_id or "anonymous")).encode()).hexdigest()[:24]


def component():
    """The Streamlit component function, or None if components cannot be loaded."""
    import streamlit.components.v1 as components
    return components.declare_component("rb_offline_store", path=str(_COMPONENT_DIR))


class Bridge:
    """Command queue and reply handling. `state` is a dict (st.session_state in the app, a plain dict in tests)."""

    def __init__(self, state: Dict[str, Any], user: str, send: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]):
        self.state, self.user, self._send = state, user_key(user), send
        state.setdefault("ofl_queue", [])
        state.setdefault("ofl_sent", None)
        state.setdefault("ofl_online", True)
        state.setdefault("ofl_error", "")
        state.setdefault("ofl_records", None)           # None = not read yet

    # ---- commands
    def _enqueue(self, op: str, **payload) -> str:
        key = payload.get("record", {}).get("local_id") or payload.get("local_id")
        queue: List[Dict[str, Any]] = self.state["ofl_queue"]
        if op == "put":                                   # a newer put replaces an older one that is still waiting
            queue[:] = [c for c in queue if not (c["op"] == "put" and c["record"]["local_id"] == key
                                                  and c is not self.state["ofl_sent"])]
        if op in ("delete", "clear"):                     # nothing waiting for a deleted draft is worth writing
            queue[:] = [c for c in queue if not (c["op"] == "put" and (op == "clear" or c["record"]["local_id"] == key)
                                                  and c is not self.state["ofl_sent"])]
        command = {"id": uuid.uuid4().hex, "op": op, "user": self.user, **payload}
        queue.append(command)
        return command["id"]

    def put(self, record: Dict[str, Any]) -> None:
        self._enqueue("put", record=record)

    def delete(self, local_id: str) -> None:
        self._enqueue("delete", local_id=local_id)

    def list(self) -> None:
        self._enqueue("list")

    def clear(self) -> None:
        self._enqueue("clear")

    def clear_synced(self) -> None:
        self._enqueue("clear_synced")

    def purge(self) -> None:
        self._enqueue("purge")

    # ---- once per run
    def pump(self) -> None:
        """Render the component with the next command and handle its reply."""
        queue = self.state["ofl_queue"]
        sent = self.state["ofl_sent"]
        command = sent or (queue[0] if queue else None)
        reply = self._send(command)
        if sent is not None and reply and reply.get("id") == sent["id"]:
            self._handle(sent, reply)
            queue[:] = [c for c in queue if c["id"] != sent["id"]]
            self.state["ofl_sent"] = None
            sent = None
        if sent is None and queue:
            self.state["ofl_sent"] = queue[0]
        elif sent is None:
            self.state["ofl_sent"] = None

    def _handle(self, command: Dict[str, Any], reply: Dict[str, Any]) -> None:
        self.state["ofl_online"] = bool(reply.get("online", True))
        if not reply.get("ok"):
            self.state["ofl_error"] = "This browser would not store the draft locally (private window or storage blocked)."
            return
        self.state["ofl_error"] = ""
        if command["op"] in ("list", "clear", "clear_synced"):
            self.state["ofl_ui_stale"] = True               # the page must re-render with the new list
        if command["op"] == "list":
            self.state["ofl_records"] = reply.get("data") or []
        elif command["op"] == "clear":
            self.state["ofl_records"] = []
        elif command["op"] == "clear_synced":
            self.state["ofl_records"] = [r for r in (self.state["ofl_records"] or []) if r.get("dirty")]

    @property
    def busy(self) -> bool:
        return bool(self.state["ofl_queue"])
