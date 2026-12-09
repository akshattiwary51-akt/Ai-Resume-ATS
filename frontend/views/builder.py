"""Resume Builder 2.0: autosaved drafts, editing saved resumes, dynamic sections, structured dates.

The form data lives in st.session_state["bd"] (plain dicts with stable ids); widgets are keyed by id, so
reordering or deleting one entry never moves another entry's text. Typed text is shown back with
st.text, never as Markdown or HTML. Nothing is generated: the resume contains only what you enter.
"""
import copy
import datetime
import time
import uuid

import requests
import streamlit as st

from frontend.services import api_client, builder_model as bm, builder_sync as sync_lib
from frontend.views import offline_ui
from frontend.views.scorer import _show_backend_error

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
DATE_MODES = ["Month and year", "Year only", "Exact date", "Written text", "Not set"]
SECTION_TYPES = {"text": "Free text", "bullets": "Bullet list", "records": "Entries (title, dates, details)"}
VIEWS = ["Edit", "Preview and checks", "Save version"]


# ------------------------------------------------------------------ plumbing

def _token():
    return st.session_state["access_token"]


def _call(method, path, **kwargs):
    return api_client.builder(method, path, _token(), **kwargs).json()


def _k(*parts):
    return f"bd{st.session_state.get('bd_gen', 0)}_" + "_".join(str(p) for p in parts)


def _open(data, sync, name=None):
    """Make `data` the draft on screen. A new generation prefix discards stale widget state."""
    ss = st.session_state
    ss["bd"], ss["bd_sync"] = bm_normalise(data), sync
    ss["bd_name"] = name if name is not None else sync["name"]
    ss["bd_gen"] = ss.get("bd_gen", 0) + 1
    ss["bd_mode"], ss["bd_view"] = "editor", "Edit"
    if sync["draft_id"]:
        st.query_params["draft"] = sync["draft_id"]


def bm_normalise(data):
    base = bm.blank()
    base.update({k: copy.deepcopy(v) for k, v in data.items() if k in base})
    base["contact"] = {**bm.blank()["contact"], **base["contact"]}
    base["section_order"] = bm.all_sections(base)
    return base


def _leave():
    st.query_params.pop("draft", None)
    for key in ("bd", "bd_sync", "bd_name"):
        st.session_state.pop(key, None)
    st.session_state["bd_mode"] = "library"


# ------------------------------------------------------------------ inputs

def _text(item, field, label, key, area=False, **kwargs):
    widget = st.text_area if area else st.text_input
    item[field] = widget(label, value=item.get(field) or "", key=_k(item["id"], key or field), **kwargs)


def _lines(item, field, label, key, height=110, help=None, split=False):
    """A list of strings edited as one line per item (or comma-separated when split=True)."""
    current = item.get(field, [])
    shown = ", ".join(current) if split else "\n".join(current)
    raw = st.text_area(label, value=shown, key=_k(item["id"], key or field), height=height, help=help)
    parts = raw.replace("\n", ",").split(",") if split else raw.splitlines()
    item[field] = [p.strip() for p in parts if p.strip()]


def _date(item, field, label, key=None):
    value = item[field]
    if value.get("text"):
        mode = "Written text"
    elif value.get("year") and value.get("month") and value.get("day"):
        mode = "Exact date"
    elif value.get("year") and value.get("month"):
        mode = "Month and year"
    elif value.get("year"):
        mode = "Year only"
    else:
        mode = "Not set"
    base = _k(item["id"], key or field)
    mode = st.selectbox(label, DATE_MODES, index=DATE_MODES.index(mode), key=base + "_mode")
    year0 = value.get("year") or datetime.date.today().year
    new = bm.empty_date()
    cols = st.columns(3)
    if mode in ("Month and year", "Exact date"):
        month = cols[0].selectbox("Month", range(1, 13), index=(value.get("month") or 1) - 1,
                                  format_func=lambda m: MONTHS[m - 1], key=base + "_month")
        new["month"] = month
    if mode != "Not set" and mode != "Written text":
        new["year"] = cols[1].number_input("Year", 1900, 2100, year0, key=base + "_year")
    if mode == "Exact date":
        new["day"] = cols[2].number_input("Day", 1, 31, value.get("day") or 1, key=base + "_day")
    if mode == "Written text":
        new["text"] = st.text_input("Date as written", value=value.get("text") or "", max_chars=60,
                                    key=base + "_text", help="Kept exactly as typed. It is not checked or sorted.")
    item[field] = new


def _current_toggle(item, label):
    item["is_current"] = st.checkbox(label, value=bool(item.get("is_current")), key=_k(item["id"], "current"))


# ------------------------------------------------------------------ entry lists

def _entries(items, label, draw, add_label, prefix, kind, **new_kwargs):
    """Draw a list of entries with move, duplicate and remove buttons. Actions apply after drawing."""
    action = None
    for n, item in enumerate(items):
        with st.container(border=True):
            st.caption(f"{label} {n + 1}")
            draw(item)
            cols = st.columns(4)
            if cols[0].button("↑ Up", key=_k(item["id"], "up"), disabled=n == 0):
                action = ("up", item["id"])
            if cols[1].button("↓ Down", key=_k(item["id"], "down"), disabled=n == len(items) - 1):
                action = ("down", item["id"])
            if cols[2].button("Duplicate", key=_k(item["id"], "dup")):
                action = ("dup", item["id"])
            if cols[3].button("Remove", key=_k(item["id"], "rm")):
                action = ("rm", item["id"])
    if action:
        verb, item_id = action
        at = bm.index_of(items, item_id)
        if verb == "up":
            bm.move(items, item_id, -1)
        elif verb == "down":
            bm.move(items, item_id, 1)
        elif verb == "dup":
            items.insert(at + 1, bm.reid(items[at]))
        else:
            del items[at]
        st.rerun()
    if st.button(add_label, key=_k(prefix, "add")):
        items.append(bm.new_entry(kind, **new_kwargs))
        st.rerun()


def _job(item):
    cols = st.columns(2)
    with cols[0]:
        _text(item, "title", "Job title", "title", max_chars=160)
    with cols[1]:
        _text(item, "company", "Company", "company", max_chars=160)
    _text(item, "location", "Location", "location", max_chars=120)
    cols = st.columns(2)
    with cols[0]:
        _date(item, "start", "Start date")
    _current_toggle(item, "I currently work here")
    if item["is_current"]:
        item["end"] = bm.empty_date()
        cols[1].caption("End date: Present")
    else:
        with cols[1]:
            _date(item, "end", "End date")
    _lines(item, "bullets", "What you did, one bullet per line", "bullets", 140,
           "Say what you did, what you used and the result, if you know it.")


def _project(item):
    _text(item, "name", "Project name", "name", max_chars=160)
    _lines(item, "technologies", "Technologies, separated by commas", "tech", 70, split=True)
    _lines(item, "links", "Links, one per line", "links", 70)
    _lines(item, "bullets", "What you built, one bullet per line", "bullets", 120)


def _school(item):
    cols = st.columns(2)
    with cols[0]:
        _text(item, "degree", "Degree", "degree", max_chars=200)
    with cols[1]:
        _text(item, "school", "School", "school", max_chars=200)
    _text(item, "location", "Location", "location", max_chars=120)
    cols = st.columns(2)
    with cols[0]:
        _date(item, "start", "Start date")
    _current_toggle(item, "I am currently studying here")
    if item["is_current"]:
        item["end"] = bm.empty_date()
        with cols[1]:
            _date(item, "expected", "Expected graduation")
    else:
        item["expected"] = bm.empty_date()
        with cols[1]:
            _date(item, "end", "End date")
    _lines(item, "details", "Details (grade, honours, coursework), one per line", "details", 90)


def _cert(item):
    cols = st.columns(2)
    with cols[0]:
        _text(item, "name", "Certification", "name", max_chars=200)
    with cols[1]:
        _text(item, "issuer", "Issuing organization", "issuer", max_chars=200)
    cols = st.columns(2)
    with cols[0]:
        _date(item, "issued", "Issued")
    with cols[1]:
        _date(item, "expires", "Expires (leave Not set if it does not)")
    _text(item, "url", "Credential link", "url", max_chars=300)


def _record(item):
    cols = st.columns(2)
    with cols[0]:
        _text(item, "title", "Title", "title", max_chars=200)
    with cols[1]:
        _text(item, "organization", "Organization", "org", max_chars=200)
    cols = st.columns(2)
    with cols[0]:
        _date(item, "start", "Start / date")
    _current_toggle(item, "Ongoing")
    if item["is_current"]:
        item["end"] = bm.empty_date()
    else:
        with cols[1]:
            _date(item, "end", "End date (optional)")
    _text(item, "description", "Details", "desc", area=True, height=90, max_chars=2000)


# ------------------------------------------------------------------ sections

def _contact(data):
    contact = data["contact"]
    holder = {"id": "contact", **contact}
    cols = st.columns(2)
    with cols[0]:
        _text(holder, "name", "Full name *", "name", max_chars=120)
        _text(holder, "phone", "Phone", "phone", max_chars=60)
    with cols[1]:
        _text(holder, "email", "Email", "email", max_chars=160)
        _text(holder, "location", "City, Country", "location", max_chars=120)
    _lines(holder, "links", "Links, one per line (LinkedIn, GitHub, portfolio)", "links", 80)
    _lines(holder, "extra_lines", "Other contact lines (optional), one per line", "extra", 60)
    contact.update({k: holder[k] for k in ("name", "email", "phone", "location", "links", "extra_lines")})


def _custom(section):
    cols = st.columns(2)
    with cols[0]:
        _text(section, "title", "Section title", "title", max_chars=120)
    kinds = list(SECTION_TYPES)
    with cols[1]:
        section["type"] = st.selectbox("Layout", kinds, index=kinds.index(section["type"]),
                                       format_func=SECTION_TYPES.get, key=_k(section["id"], "type"))
    if section["type"] == "text":
        _text(section, "text", "Text", "text", area=True, height=140, max_chars=5000)
    elif section["type"] == "bullets":
        _lines(section, "items", "One item per line", "items", 140)
    else:
        _entries(section["records"], "Entry", _record, "Add entry", section["id"], "records")


def _draw_section(data, section_id):
    if section_id == "summary":
        holder = {"id": "summary", "text": data["summary"]}
        _text(holder, "text", "Two or three sentences about you", "text", area=True, height=100, max_chars=5000,
              help="Mention only what you can back up in the sections below.")
        data["summary"] = holder["text"]
    elif section_id == "skills":
        holder = {"id": "skills", "skills": data["skills"]}
        _lines(holder, "skills", "Skills, separated by commas or new lines", "skills", 90, split=True,
               help="List skills you really use. The scorer checks them against your experience and projects.")
        data["skills"] = holder["skills"]
    elif section_id == "experience":
        _entries(data["experience"], "Job", _job, "➕ Add a job", "experience", "experience")
    elif section_id == "projects":
        _entries(data["projects"], "Project", _project, "➕ Add a project", "projects", "projects")
    elif section_id == "education":
        _entries(data["education"], "School", _school, "➕ Add education", "education", "education")
    elif section_id == "certifications":
        _entries(data["certifications"], "Certification", _cert, "➕ Add a certification", "certifications",
                 "certifications")
    else:
        section = next(s for s in data["custom_sections"] if s["id"] == section_id)
        _custom(section)


def _section_manager(data):
    """Reorder, hide, duplicate and delete sections, and add custom ones."""
    order, action = bm.all_sections(data), None
    data["section_order"] = order
    with st.expander("Sections: order, visibility, additional sections"):
        for n, sid in enumerate(order):
            custom = next((s for s in data["custom_sections"] if s["id"] == sid), None)
            cols = st.columns([4, 1, 1, 2, 1, 1])
            cols[0].text(bm.section_title(data, sid) + ("  (additional)" if custom else ""))
            if cols[1].button("↑", key=_k(sid, "sup"), disabled=n == 0):
                action = ("up", sid)
            if cols[2].button("↓", key=_k(sid, "sdown"), disabled=n == len(order) - 1):
                action = ("down", sid)
            shown = (custom["visible"] if custom else sid not in data["hidden_sections"])
            now_shown = cols[3].checkbox("Show", value=shown, key=_k(sid, "show"))
            if now_shown != shown:
                if custom:
                    custom["visible"] = now_shown
                else:
                    hidden = set(data["hidden_sections"]) - {sid}
                    data["hidden_sections"] = list(hidden | (set() if now_shown else {sid}))
            if custom:
                if cols[4].button("⧉", key=_k(sid, "sdup"), help="Duplicate this section"):
                    action = ("dup", sid)
                if cols[5].button("🗑", key=_k(sid, "sdel"), help="Delete this section and its content"):
                    action = ("del", sid)
        cols = st.columns([3, 2])
        preset = cols[0].selectbox("Add a section", list(bm.PRESETS), key=_k("preset"))
        if cols[1].button("➕ Add section", key=_k("addsec")):
            section = bm.new_entry("custom_sections", "" if preset == "Custom section" else preset, bm.PRESETS[preset])
            data["custom_sections"].append(section)
            data["section_order"].append(section["id"])
            st.rerun()
    if action:
        verb, sid = action
        if verb in ("up", "down"):
            bm.move(order, sid, -1 if verb == "up" else 1)
            data["section_order"] = order
        elif verb == "dup":
            source = next(s for s in data["custom_sections"] if s["id"] == sid)
            copy_ = bm.reid(source)
            copy_["title"] = f"{source['title']} (copy)"[:120]
            data["custom_sections"].append(copy_)
            data["section_order"].insert(order.index(sid) + 1, copy_["id"])
        else:
            data["custom_sections"] = [s for s in data["custom_sections"] if s["id"] != sid]
            data["section_order"] = [i for i in order if i != sid]
        st.rerun()


# ------------------------------------------------------------------ editor

def _status_line(sync, data, name):
    label = sync["status"]
    icon = {"Saved": "✅", "Saving...": "⏳", "Unsaved changes": "✏️", "Offline changes pending": "📴",
            "Save failed": "⚠️", "Recovering draft": "🔄", "New resume": "🆕"}.get(label, "")
    st.caption(f"{icon} **{label}**" + (f" · {sync['message']}" if sync["message"] else "")
               + (f" · revision {sync['revision']}" if sync["revision"] else ""))


def _conflict_box(sync):
    """Both copies are kept until the person decides: nothing is overwritten silently."""
    ss = st.session_state
    ss["bd_conflict_drawn"] = sync["conflict"]
    if sync["conflict"] is None:
        return
    st.error("This draft changed somewhere else (another tab or device, or it was deleted). Your copy and the "
             "saved copy are both being kept. Choose what to do.")
    if sync["conflict"] == -1:                                   # the server copy no longer exists
        cols = st.columns(2)
        if cols[0].button("Save my copy as a new draft", key="bd_recreate", type="primary"):
            sync_lib.recreate(sync)
            st.rerun()
        with cols[1].popover("Discard my copy"):
            st.warning("This deletes your unsynchronised changes from this device.")
            if st.button("Yes, discard", key="bd_discard"):
                offline_ui.forget(sync)
                _leave()
                st.rerun()
        return
    try:
        server = _call("GET", f"drafts/{sync['draft_id']}")
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return
    mine = ss["bd"]
    parts = bm.diff_sections(mine, server["data"])
    st.caption(f"Saved copy: revision {server['revision']}, last saved {str(server.get('updated_at', ''))[:16].replace('T', ' ')}.")
    choices = {}
    if not parts:
        st.info("The two copies have the same content. Only the name or revision differs.")
    for part in parts:
        with st.container(border=True):
            st.markdown(f"**{part['title']}**")
            cols = st.columns(2)
            choices[part["key"]] = "mine" if cols[0].radio(
                "Use", ["Mine", "Saved copy"], key=f"bd_choice_{part['key']}", horizontal=True,
                label_visibility="collapsed") == "Mine" else "theirs"
            with cols[1].expander("Compare"):
                theirs = server["data"]
                get = (lambda d: next((x for x in d.get("custom_sections", []) if x["id"] == part["key"]), None)
                       if part["key"] not in bm.PARTS + ["layout"] else
                       ([d.get("section_order"), d.get("hidden_sections")] if part["key"] == "layout"
                        else d.get(part["key"])))
                st.caption("Mine")
                st.json(get(mine), expanded=False)
                st.caption("Saved copy")
                st.json(get(theirs), expanded=False)
    cols = st.columns(3)
    if cols[0].button("Apply my choices", key="bd_apply_merge", type="primary"):
        merged = bm.merge_sections(mine, server["data"], choices)
        sync_lib.resolve_with(sync, merged, ss["bd_name"], server)
        ss["bd"], ss["bd_gen"] = bm_normalise(merged), ss.get("bd_gen", 0) + 1
        st.rerun()
    if cols[1].button("Keep all of mine (overwrite saved copy)", key="bd_keep_mine"):
        sync_lib.keep_mine(sync, server["revision"])
        st.rerun()
    if cols[2].button("Keep both: save mine as a separate draft", key="bd_keep_both"):
        try:
            _call("POST", "drafts", json={"data": mine, "name": f"{ss['bd_name']} (my changes)"[:200],
                                          "client_key": uuid.uuid4().hex})
        except requests.RequestException as exc:
            _show_backend_error(exc)
            return
        offline_ui.forget(sync)
        _open(server["data"], sync_lib.from_draft(server), server["name"])
        st.rerun()


def _flush():
    """Save right now, ignoring the debounce. True if everything on screen is saved."""
    ss = st.session_state
    sync_lib.tick(ss["bd_sync"], ss["bd"], ss["bd_name"], _call, time.time(), debounce=0)
    return not sync_lib.is_dirty(ss["bd_sync"], ss["bd"], ss["bd_name"])


@st.fragment(run_every=3)
def _autosave_fragment():
    ss = st.session_state
    if "bd_sync" not in ss or ss.get("bd_mode") != "editor":
        return
    try:
        sync_lib.observe(ss["bd_sync"], ss["bd"], ss["bd_name"], time.time())
        sync_lib.tick(ss["bd_sync"], ss["bd"], ss["bd_name"], _call, time.time())
    except Exception:                                           # never let a background save crash the page
        ss["bd_sync"].update(status="Save failed", message="The draft could not be saved.")
    if ss["bd_sync"]["draft_id"] and st.query_params.get("draft") != ss["bd_sync"]["draft_id"]:
        st.query_params["draft"] = ss["bd_sync"]["draft_id"]
    offline_ui.mirror(ss["bd_sync"], ss["bd"], ss["bd_name"])
    if ss["bd_sync"]["conflict"] != ss.get("bd_conflict_drawn"):
        st.rerun(scope="app")                         # found during a background save: draw the choices now
    _status_line(ss["bd_sync"], ss["bd"], ss["bd_name"])
    if ss["bd_sync"]["status"] == "Save failed" and not ss["bd_sync"]["conflict"] and ss["bd_sync"]["outbox"]:
        if st.button("Retry now", key="bd_retry"):
            sync_lib.retry_now(ss["bd_sync"])


def _preview(data):
    try:
        result = _call("POST", "preview", json={"data": data})
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return None
    st.warning(result["label"])
    _issues(result["issues"])
    st.text(result["text"])
    return result


def _issues(issues):
    errors = [i for i in issues if i["severity"] == "error"]
    for i in errors:
        st.error(i["message"])
    for i in issues:
        if i["severity"] != "error":
            st.warning(i["message"])
    if not issues:
        st.success("No problems found.")
    return errors


def _recovery_box(sync):
    """For a resume rebuilt from plain text: show what is uncertain and require approval.
    Returns None if no review is needed, else whether the person approved."""
    if not sync["base_version_id"] or not sync["draft_id"]:
        return None
    try:
        view = _call("GET", f"drafts/{sync['draft_id']}")
    except requests.RequestException:
        return None
    report = view.get("recovery")
    if report is None:
        return None
    st.warning(report["note"])
    for item in report["uncertain"]:
        st.caption(f"Uncertain · {item['section']}: {item['reason']}")
    if report["changed_lines"]:
        with st.expander(f"{len(report['changed_lines'])} line(s) that do not match the original word for word"):
            for line in report["changed_lines"]:
                st.text(f"{line['line']}  [missing: {', '.join(line['missing_words'])}]")
    return st.checkbox("I have reviewed the recovered sections and want to save this version",
                       key=_k("approve_recovery"))


def _save_version(data):
    ss = st.session_state
    sync = ss["bd_sync"]
    st.caption("Saving makes a new numbered version. Earlier versions are never overwritten.")
    cols = st.columns(2)
    name = cols[0].text_input("Version name", value=ss["bd_name"], max_chars=200, key=_k("vname"))
    role = cols[1].text_input("Target role (optional)", max_chars=120, key=_k("vrole"))
    summary = st.text_input("What changed? (optional)", max_chars=300, key=_k("vsummary"))
    try:
        issues = _call("POST", "preview", json={"data": data})["issues"]
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return
    blocking = _issues(issues)
    approve = _recovery_box(sync)
    if st.button("Save as new version", type="primary", disabled=bool(blocking) or approve is False,
                 key=_k("finalize")):
        ss["bd_name"] = name or ss["bd_name"]
        if not _flush():
            st.error(sync["message"] or "Your draft could not be saved first, so no version was made.")
            return
        try:
            result = _call("POST", f"drafts/{sync['draft_id']}/finalize",
                           json={"revision": sync["revision"], "name": name, "change_summary": summary,
                                 "target_role": role, "approve_recovery": bool(approve)})
        except requests.RequestException as exc:
            _show_backend_error(exc)
            return
        offline_ui.forget(sync)
        _leave()
        ss["bd_result"] = result["version"]
        st.rerun()


def _local_controls(sync, data):
    with st.expander("Offline copy on this device"):
        offline_ui.privacy_notice()
        st.caption(f"Changes waiting to be sent: {sync_lib.pending(sync)}"
                   + (f" · last synchronised {str(sync['synced_at'])[:16].replace('T', ' ')}" if sync["synced_at"] else ""))
        if st.session_state.get("ofl_error"):
            st.warning(st.session_state["ofl_error"])
        if not st.session_state.get("ofl_online", True):
            st.warning("Your browser reports that it is offline.")
        offline_ui.retention_picker()
        unsynced = sync_lib.is_dirty(sync, data, st.session_state["bd_name"]) or bool(sync["outbox"])
        with st.popover("Delete this local copy"):
            st.warning("Your unsynchronised changes would be lost." if unsynced
                       else "The server copy is not affected.")
            if st.button("Delete local copy", key="bd_del_local"):
                offline_ui.forget(sync, data, st.session_state["bd_name"])
                st.rerun()


def _editor():
    ss = st.session_state
    data, sync = ss["bd"], ss["bd_sync"]
    top = st.columns([3, 1])
    ss["bd_name"] = top[0].text_input("Resume name", value=ss["bd_name"], max_chars=200, key=_k("name"))
    if top[1].button("← Library", key=_k("back")):
        if sync_lib.is_dirty(sync, data, ss["bd_name"]) and not _flush():
            ss["bd_confirm_leave"] = True
        else:
            _leave()
            st.rerun()
    if ss.get("bd_confirm_leave"):
        st.warning("Your latest changes are not saved yet. If you leave now they are lost.")
        cols = st.columns(2)
        if cols[0].button("Stay and keep editing", key=_k("stay")):
            ss.pop("bd_confirm_leave")
            st.rerun()
        if cols[1].button("Leave without saving", key=_k("leave")):
            ss.pop("bd_confirm_leave")
            _leave()
            st.rerun()
    ss["bd_conflict_drawn"] = sync["conflict"]        # what this run is about to draw
    _autosave_fragment()
    _conflict_box(sync)
    view = st.radio("View", VIEWS, horizontal=True, key="bd_view", label_visibility="collapsed")
    if view == "Edit":
        st.subheader("Contact")
        _contact(data)
        _section_manager(data)
        for sid in bm.all_sections(data):
            hidden = (sid in data["hidden_sections"]) or any(
                s["id"] == sid and not s["visible"] for s in data["custom_sections"])
            st.subheader(bm.section_title(data, sid) + ("  (hidden from the resume)" if hidden else ""))
            _draw_section(data, sid)
    elif view == "Preview and checks":
        _preview(data)
    else:
        _save_version(data)
    # After the widgets have written their values: this is when the content last changed.
    sync_lib.observe(sync, data, ss["bd_name"], time.time())
    offline_ui.mirror(sync, data, ss["bd_name"])
    _local_controls(sync, data)


# ------------------------------------------------------------------ library

def _download(version_id, version_name, status):
    cols = st.columns(3)
    templates = status.get("templates", {"classic": "Classic"})
    fmt = cols[0].selectbox("Format", ["pdf", "docx"], key=f"bl_fmt_{version_id}")
    template = cols[1].selectbox("Layout", list(templates), format_func=templates.get, key=f"bl_tpl_{version_id}")
    if fmt == "pdf" and not status.get("exports", {}).get("pdf", {}).get("available", True):
        cols[2].caption("PDF is unavailable on this server. Use DOCX.")
        return
    if cols[2].button("Prepare download", key=f"bl_prep_{version_id}"):
        try:
            st.session_state[f"bl_file_{version_id}"] = api_client.optimizer(
                "GET", f"versions/{version_id}/export", _token(), params={"format": fmt, "template": template}).content
            st.session_state[f"bl_fn_{version_id}"] = f"{version_name}.{fmt}"
        except requests.RequestException as exc:
            _show_backend_error(exc)
    if st.session_state.get(f"bl_file_{version_id}"):
        st.download_button("Download", st.session_state[f"bl_file_{version_id}"],
                           file_name=st.session_state[f"bl_fn_{version_id}"], key=f"bl_dl_{version_id}")


def _resume_card(resume, status):
    ss, vid = st.session_state, resume["version_id"]
    title = f"{resume['name']} · v{resume['version_number']} · {resume['created_at'][:10]}"
    with st.expander(title):
        st.caption(f"Status: {resume['status']} · Source: {resume['source']}"
                   + (f" · Target: {resume['target_role']}" if resume.get("target_role") else "")
                   + (f" · {resume['change_summary']}" if resume.get("change_summary") else ""))
        cols = st.columns(5)
        if cols[0].button("Edit", key=f"bl_edit_{vid}", type="primary"):
            try:
                draft = _call("POST", f"resumes/{vid}/edit")
                if draft.get("imported"):
                    st.session_state["bd_notice"] = ("This resume was not made in the builder, so its text was "
                                                     "converted to sections. Check each section before saving.")
                _open(draft["data"], sync_lib.from_draft(draft), draft["name"])
                st.rerun()
            except requests.RequestException as exc:
                _show_backend_error(exc)
        if cols[1].button("Duplicate", key=f"bl_dup_{vid}"):
            try:
                _call("POST", f"resumes/{vid}/duplicate")
                st.rerun()
            except requests.RequestException as exc:
                _show_backend_error(exc)
        if cols[2].button("Restore as new", key=f"bl_restore_{vid}", help="Makes a new version with this content"):
            try:
                _call("POST", f"resumes/{vid}/restore")
                st.rerun()
            except requests.RequestException as exc:
                _show_backend_error(exc)
        if cols[3].button("Optimize", key=f"bl_opt_{vid}"):
            ss["opt_source"], ss["opt_pick"], ss["current_view"] = "Use a saved version", vid, "optimizer"
            st.rerun()
        if cols[4].toggle("Preview", key=f"bl_pv_{vid}"):
            try:
                st.text(_call("GET", f"resumes/{vid}")["text"])
            except requests.RequestException as exc:
                _show_backend_error(exc)
        new_name = st.text_input("Rename", value=resume["name"], max_chars=200, key=f"bl_name_{vid}")
        if new_name != resume["name"] and st.button("Save name", key=f"bl_rename_{vid}"):
            try:
                _call("PATCH", f"resumes/{vid}", json={"name": new_name})
                st.rerun()
            except requests.RequestException as exc:
                _show_backend_error(exc)
        with st.popover("Export"):
            _download(vid, resume["name"], status)
        with st.popover("Delete"):
            st.warning("Deleting removes this version permanently. Versions made from it are kept unless you "
                       "tick the box below.")
            cascade = st.checkbox("Also delete versions made from this one", key=f"bl_casc_{vid}")
            if st.button("Delete this version", key=f"bl_del_{vid}"):
                try:
                    _call("DELETE", f"resumes/{vid}", params={"cascade": str(cascade).lower()})
                    st.rerun()
                except requests.RequestException as exc:
                    _show_backend_error(exc)


def _delete_draft(draft_id):
    """Delete a draft and its local copies. If the server cannot be reached the deletion is kept and sent later."""
    ss, bridge = st.session_state, offline_ui.bridge()
    for record in [r for r in (ss.get("ofl_records") or []) if r.get("draft_id") == draft_id]:
        bridge.delete(record["local_id"])
    try:
        _call("DELETE", f"drafts/{draft_id}")
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 404:
            _show_backend_error(exc)
            return
    except requests.RequestException as exc:
        if not _reachable_error(exc):
            _show_backend_error(exc)
            return
        bridge.put({"v": 1, "kind": "delete", "local_id": f"del-{draft_id}", "draft_id": draft_id, "dirty": True,
                    "name": "(pending deletion)", "outbox": [], "updated_at": datetime.datetime.now(
                        datetime.timezone.utc).isoformat(), "retention_days": 0})
        st.info("The server cannot be reached. The draft will be deleted when the connection returns.")
        return
    st.rerun()


def _library(status):
    ss = st.session_state
    if ss.get("bd_notice"):
        st.info(ss.pop("bd_notice"))
    if ss.get("bd_result"):
        saved = ss.pop("bd_result")
        st.success(f"Saved “{saved['name']}” as version {saved['version_number']}.")
    if st.button("➕ Start a new resume", type="primary", key="bl_new"):
        _open(bm.blank(), sync_lib.new_sync())
        st.rerun()
    try:
        drafts = _call("GET", "drafts")
        resumes = _call("GET", "resumes", params={"limit": 50})
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return
    st.markdown("### Drafts in progress")
    if not drafts:
        st.caption("No drafts. Anything you start is saved automatically as a draft.")
    for draft in drafts:
        cols = st.columns([4, 1, 1])
        cols[0].text(f"{draft['name']} · edited {draft['updated_at'][:16].replace('T', ' ')}"
                     + (" · editing a saved resume" if draft.get("base_version_id") else ""))
        if cols[1].button("Continue", key=f"bl_cont_{draft['id']}"):
            try:
                full = _call("GET", f"drafts/{draft['id']}")
                _open(full["data"], sync_lib.from_draft(full), full["name"])
                st.rerun()
            except requests.RequestException as exc:
                _show_backend_error(exc)
        with cols[2].popover("Delete"):
            st.warning("This deletes the draft. Saved versions are not affected.")
            if st.button("Delete draft", key=f"bl_ddel_{draft['id']}"):
                _delete_draft(draft["id"])
    st.markdown("### Saved resumes")
    if not resumes:
        st.caption("No saved resumes yet.")
    for resume in resumes:
        _resume_card(resume, status)


def _reachable_error(exc) -> bool:
    return isinstance(exc, (requests.ConnectionError, requests.Timeout))


def _restore(record):
    try:
        sync, data, name = sync_lib.from_record(record)
    except ValueError:
        st.error("This local copy could not be read. It was not changed; you can delete it below.")
        return False
    _open(data, sync, name)
    st.session_state["bd_sync"]["status"] = "Recovering draft"
    return True


def _local_panel():
    """Drafts kept in this browser: restore, delete, privacy."""
    ss = st.session_state
    records = [r for r in (ss.get("ofl_records") or []) if r.get("kind") != "delete"]
    waiting = [r for r in (ss.get("ofl_records") or []) if r.get("kind") == "delete"]
    unsynced = [r for r in records if r.get("dirty")]
    kept = [r for r in records if not r.get("dirty")]
    if ss.get("ofl_error"):
        st.warning(ss["ofl_error"])
    if unsynced:
        st.warning(f"{len(unsynced)} draft(s) on this device have changes that are not saved to your account yet. "
                   "Restore one to continue; it synchronises as soon as the server can be reached.")
    for record in unsynced + kept:
        pending_count = len(record.get("outbox", []))
        cols = st.columns([4, 1, 1])
        cols[0].text(f"{'⚠ ' if record.get('dirty') else ''}{record.get('name', 'Untitled')} · "
                     f"{'unsynchronised' if record.get('dirty') else 'synchronised copy'} · "
                     f"{str(record.get('updated_at', ''))[:16].replace('T', ' ')}"
                     + (f" · {pending_count} change(s) waiting" if pending_count else ""))
        if cols[1].button("Restore", key=f"lc_restore_{record['local_id']}", type="primary" if record.get("dirty") else "secondary"):
            if _restore(record):
                st.rerun()
        with cols[2].popover("Delete"):
            st.warning("These changes are not saved anywhere else." if record.get("dirty")
                       else "The saved draft on the server is not affected.")
            sure = st.checkbox("Yes, delete this local copy", key=f"lc_sure_{record['local_id']}") if record.get("dirty") else True
            if st.button("Delete local copy", key=f"lc_del_{record['local_id']}", disabled=not sure):
                offline_ui.bridge().delete(record["local_id"])
                ss["ofl_records"] = [r for r in ss["ofl_records"] if r.get("local_id") != record["local_id"]]
                st.rerun()
    if waiting:
        st.caption(f"{len(waiting)} deletion(s) will be sent when the server can be reached.")
    with st.expander("Local data and privacy"):
        offline_ui.privacy_notice()
        offline_ui.retention_picker()
        sure = st.checkbox("I understand this also deletes changes that are not saved to my account",
                           key="lc_all_sure") if unsynced else True
        if st.button("Delete all local resume data", key="lc_clear", disabled=not sure):
            offline_ui.bridge().clear()
            st.rerun()


def _drain_deletes():
    """Send deletions that could not be sent earlier."""
    ss = st.session_state
    for record in list(ss.get("ofl_records") or []):
        if record.get("kind") == "delete":
            try:
                _call("DELETE", f"drafts/{record['draft_id']}")
            except requests.HTTPError as exc:
                if exc.response is None or exc.response.status_code != 404:
                    continue
            except requests.RequestException:
                return
            offline_ui.bridge().delete(record["local_id"])
            ss["ofl_records"] = [r for r in ss["ofl_records"] if r.get("local_id") != record["local_id"]]


def _recover() -> bool:
    """Reopen a draft after a refresh or restart. The newest content wins: unsynchronised local changes
    first, then the server copy. Returns True while still waiting for the browser."""
    ss = st.session_state
    draft_id = st.query_params.get("draft")
    if not draft_id or "bd" in ss:
        return False
    if not offline_ui.ready():
        st.info("Looking for your draft…")
        return True
    local = [r for r in ss["ofl_records"] if r.get("draft_id") == draft_id and r.get("kind") != "delete"]
    dirty = [r for r in local if r.get("dirty")]
    if dirty:
        if _restore(dirty[0]):
            st.toast("Restored your unsynchronised changes from this device.")
        return False
    try:
        draft = _call("GET", f"drafts/{draft_id}")
    except requests.RequestException as exc:
        if _reachable_error(exc) and local and _restore(local[0]):
            return False
        st.query_params.pop("draft", None)
        st.warning("That draft could not be opened. It may have been deleted or saved as a version.")
        return False
    sync = sync_lib.from_draft(draft)
    _open(draft["data"], sync, draft["name"])
    ss["bd_sync"]["status"] = "Saved"
    st.toast("Draft restored.")
    return False


def render():
    st.title("📝 Resume Builder")
    ss = st.session_state
    if not ss.get("access_token"):
        st.info("Sign in to build and save a resume.")
        return
    reachable, status = True, None
    try:
        status = _call("GET", "status")
    except requests.RequestException as exc:
        if not _reachable_error(exc):
            _show_backend_error(exc)
            return
        reachable = False
    if reachable and not status["ready"]:
        st.error(status["message"])
        st.caption("Setup steps: docs/RESUME_BUILDER_DATABASE_SETUP.md")
        if st.button("Check again", key="bl_recheck"):
            st.rerun()
        return
    st.caption("Enter your own details. Everything you type is saved automatically as a draft. The builder "
               "arranges it in an ATS-readable layout and does not add anything you did not type.")
    if not reachable:
        st.warning("The server cannot be reached right now. You can keep editing: changes stay on this device "
                   "and are saved to your account when the connection returns.")
    if _recover():
        return
    if ss.get("bd_mode") == "editor" and "bd" in ss:
        _editor()
        return
    ss["bd_mode"] = "library"
    if offline_ui.ready():
        _local_panel()
        if reachable:
            _drain_deletes()
    if not reachable:
        if st.button("➕ Start a new resume (offline)", type="primary", key="bl_new_offline"):
            _open(bm.blank(), sync_lib.new_sync())
            st.rerun()
        return
    _library(status)
