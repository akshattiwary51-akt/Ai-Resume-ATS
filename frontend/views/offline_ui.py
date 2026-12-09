"""Streamlit glue for the browser-local draft store: bridge access, mirroring, privacy controls.

Local copies hold resume content, which is personal. They stay in this browser, are never sent anywhere
except to the signed-in user's own draft on the server, and can be deleted at any time."""
import time
from functools import lru_cache
from typing import Any, Dict, Optional

import streamlit as st

from frontend.services import builder_sync as sync_lib
from frontend.services.offline_store import DEFAULT_RETENTION, RETENTION_CHOICES, Bridge, component

SCAN_TIMEOUT = 6.0          # seconds to wait for the browser before carrying on without local drafts


@lru_cache(maxsize=1)
def _component():
    return component()


def _user() -> str:
    ss = st.session_state
    return str(ss.get("user_id") or ss.get("user_email") or "anonymous")


def _send(command: Optional[Dict[str, Any]]):
    override = st.session_state.get("ofl_send_override")      # tests plug a fake browser in here
    if override is not None:
        return override(command)
    return _component()(command=command, key="rb_offline", default=None)


def bridge() -> Bridge:
    return Bridge(st.session_state, _user(), _send)


@st.fragment(run_every=2)
def _pump_fragment() -> None:
    """Renders the invisible component with the next command and handles its reply. It runs at the end of every
    page run (so changes queued during that run are written at once) and again every 2 seconds."""
    ss = st.session_state
    if not ss.get("access_token"):
        return
    b = bridge()
    if ss.get("ofl_records") is None and "ofl_scan_at" not in ss:
        ss["ofl_scan_at"] = time.time()
        b.list()
        b.purge()
    b.pump()
    ss["ofl_busy"] = b.busy
    if ss.pop("ofl_ui_stale", False):
        st.rerun(scope="app")                                   # whole page: the list of local drafts changed


def pump() -> None:
    """Call once per run, for every page, AFTER the page content, while signed in."""
    _pump_fragment()


def ready() -> bool:
    """Has the browser told us which local drafts exist (or have we waited long enough)?"""
    ss = st.session_state
    if ss.get("ofl_records") is not None:
        return True
    if time.time() - ss.get("ofl_scan_at", time.time()) > SCAN_TIMEOUT:
        ss["ofl_records"] = []
        ss["ofl_error"] = ss.get("ofl_error") or "Local draft storage did not respond, so offline recovery is unavailable."
        return True
    return False


def retention() -> int:
    return int(st.session_state.get("ofl_retention", DEFAULT_RETENTION))


def mirror(sync, data, name) -> None:
    """Write the draft and its outbox to this browser whenever anything about it changed."""
    ss = st.session_state
    fp = sync_lib.fingerprint(data, name)
    if ss.get("ofl_suppress") == (sync["client_key"], fp):    # the person deleted the local copy; keep it deleted
        return
    signature = (fp, sync["status"], len(sync["outbox"]), sync["conflict"],
                 sync["revision"], retention(), sync["deleted"])
    if ss.get("ofl_last_signature") == signature or sync["deleted"]:
        return
    ss["ofl_last_signature"] = signature
    bridge().put(sync_lib.to_record(sync, data, name, retention()))


def forget(sync, data=None, name=None) -> None:
    """Remove this draft's local copy (after it became a saved version, or the user chose to). If the draft
    stays open, the copy is not written again until its content changes."""
    bridge().delete(sync["client_key"])
    st.session_state.pop("ofl_last_signature", None)
    if data is not None:
        st.session_state["ofl_suppress"] = (sync["client_key"], sync_lib.fingerprint(data, name))
    records = st.session_state.get("ofl_records")
    if records:
        st.session_state["ofl_records"] = [r for r in records if r.get("local_id") != sync["client_key"]]


def unsynced_records():
    return [r for r in (st.session_state.get("ofl_records") or []) if r.get("dirty") and r.get("kind") != "delete"]


def has_unsynced() -> bool:
    ss = st.session_state
    current = ss.get("bd_sync")
    if current and (current["outbox"] or (ss.get("bd") is not None and
                    sync_lib.is_dirty(current, ss["bd"], ss.get("bd_name", current["name"])))):
        return True
    return bool(unsynced_records())


def privacy_notice() -> None:
    st.caption("🔒 To protect your work if the connection drops, a copy of this draft is kept in **this browser on "
               "this device**. It is not shared and your sign-in is not stored with it.")


def retention_picker() -> None:
    options = list(RETENTION_CHOICES)
    st.selectbox("Keep the local copy after it is synchronised for", options, index=options.index(retention()),
                 format_func=RETENTION_CHOICES.get, key="ofl_retention")


def begin_sign_out() -> bool:
    """True if the sign-out may go ahead now. Otherwise the confirmation is shown by `sign_out_panel`."""
    st.session_state["signout"] = "confirm" if has_unsynced() else "clearing"
    if st.session_state["signout"] == "clearing":
        bridge().clear_synced()
    return False


def sign_out_panel() -> bool:
    """Draws the sign-out confirmation. Returns True when the browser has been cleaned and sign-out may finish."""
    ss = st.session_state
    state = ss.get("signout")
    if state == "confirm":
        st.warning("You have changes that are not synchronised yet. They are stored only in this browser.")
        if st.button("Keep them on this device and sign out", key="so_keep"):
            ss["signout"] = "clearing"
            bridge().clear_synced()
            st.rerun()
        confirm = st.checkbox("I understand unsynchronised changes will be deleted", key="so_confirm")
        if st.button("Delete them and sign out", key="so_delete", disabled=not confirm):
            ss["signout"] = "clearing"
            bridge().clear()
            st.rerun()
        if st.button("Cancel", key="so_cancel"):
            ss.pop("signout")
            st.rerun()
        return False
    if state == "clearing":
        if not ss.get("ofl_queue") and ss.get("ofl_sent") is None:
            ss.pop("signout")
            return True
        return False
    return False
