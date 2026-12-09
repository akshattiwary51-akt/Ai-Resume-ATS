"""Resume Builder 2.0 frontend tests: the data model, the autosave state machine and the Streamlit screen.
Offline: the screen talks to the real FastAPI app through a TestClient (SQLite in a temp dir)."""
import types

import pytest
import requests
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from frontend.services import api_client, builder_model as bm, builder_sync as sync_lib
from frontend.views import builder as view

BASE = "/api/v1/resume-builder/"


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    yield
    app.dependency_overrides.clear()


# ----------------------------------------------------------------- data model

def test_new_entries_get_unique_stable_ids_and_duplicates_get_fresh_ones():
    jobs = [bm.new_entry("experience") for _ in range(120)]           # no fixed cap in the model
    assert len({j["id"] for j in jobs}) == 120
    section = bm.new_entry("custom_sections", "Research", "records")
    section["records"] = [bm.new_entry("records"), bm.new_entry("records")]
    clone = bm.reid(section)
    assert clone["id"] != section["id"]
    assert {r["id"] for r in clone["records"]}.isdisjoint({r["id"] for r in section["records"]})
    assert clone["records"][0]["title"] == section["records"][0]["title"]


def test_move_swaps_neighbours_by_id_and_ignores_the_ends():
    items = [{"id": c} for c in "abc"]
    bm.move(items, "a", -1)
    bm.move(items, "c", 1)
    assert [i["id"] for i in items] == ["a", "b", "c"]
    bm.move(items, "a", 1)
    assert [i["id"] for i in items] == ["b", "a", "c"]
    order = ["x", "y"]
    bm.move(order, "y", -1)
    assert order == ["y", "x"]


def test_section_order_is_repaired_and_includes_custom_sections():
    data = bm.blank()
    custom = bm.new_entry("custom_sections", "Awards")
    data["custom_sections"].append(custom)
    data["section_order"] = ["skills", "skills", "gone"]
    order = bm.all_sections(data)
    assert order[0] == "skills" and len(order) == len(set(order)) == 7 and custom["id"] in order
    assert bm.section_title(data, custom["id"]) == "Awards"


# ----------------------------------------------------------- autosave machine

class FakeServer:
    def __init__(self):
        self.calls, self.revision, self.fail = [], 0, None

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if self.fail:
            raise self.fail
        self.revision += 1
        return {"id": "d1", "revision": self.revision, "last_autosave_at": "t"}


def http_error(code, detail):
    response = requests.Response()
    response.status_code = code
    response._content = ('{"detail": %s}' % detail).encode()
    return requests.HTTPError(response=response)


def test_nothing_is_saved_until_typing_pauses_then_one_draft_is_created_then_patched():
    sync, server, data = sync_lib.new_sync(), FakeServer(), bm.blank()
    sync_lib.observe(sync, data, "Untitled", 100.0)
    data["summary"] = "x"
    sync_lib.observe(sync, data, "Untitled", 100.5)
    assert sync["status"] == "Unsaved changes"
    assert not sync_lib.tick(sync, data, "Untitled", server, 101.0) and not server.calls   # inside the debounce
    assert sync_lib.tick(sync, data, "Untitled", server, 103.0)
    assert server.calls[0][:2] == ("POST", "drafts") and server.calls[0][2]["json"]["client_key"] == sync["client_key"]
    assert sync["status"] == "Saved" and sync["revision"] == 1
    data["summary"] = "xy"
    sync_lib.observe(sync, data, "Untitled", 110.0)
    assert sync_lib.tick(sync, data, "Untitled", server, 113.0)
    assert server.calls[1][:2] == ("PATCH", "drafts/d1") and server.calls[1][2]["json"]["revision"] == 1
    assert not sync_lib.tick(sync, data, "Untitled", server, 120.0)          # clean: no request


def test_offline_changes_are_kept_retried_with_backoff_and_saved_once_back_online():
    sync, server, data = sync_lib.new_sync(), FakeServer(), bm.blank()
    data["summary"] = "important"
    sync_lib.observe(sync, data, "R", 0.0)
    server.fail = requests.ConnectionError("down")
    assert not sync_lib.tick(sync, data, "R", server, 5.0)
    assert sync["status"] == "Offline changes pending" and sync_lib.is_dirty(sync, data, "R")
    calls = len(server.calls)
    assert not sync_lib.tick(sync, data, "R", server, 5.5) and len(server.calls) == calls   # backing off
    server.fail = None
    assert sync_lib.tick(sync, data, "R", server, 20.0)
    assert sync["status"] == "Saved" and server.calls[-1][1] == "drafts"
    assert server.calls[-1][2]["json"]["client_key"] == server.calls[0][2]["json"]["client_key"]  # same key: no duplicate


def test_revision_conflict_stops_saving_until_the_user_chooses():
    sync = sync_lib.from_draft({"id": "d1", "name": "R", "revision": 3, "data": bm.blank(), "last_autosave_at": "t"})
    data, server = bm.blank(), FakeServer()
    data["summary"] = "mine"
    sync_lib.observe(sync, data, "R", 0.0)
    server.fail = http_error(409, '{"code": "revision_conflict", "message": "m", "current_revision": 5}')
    assert not sync_lib.tick(sync, data, "R", server, 10.0)
    assert sync["conflict"] == 5 and sync["status"] == "Save failed"
    server.fail = None
    n = len(server.calls)
    assert not sync_lib.tick(sync, data, "R", server, 99.0) and len(server.calls) == n   # no silent overwrite
    sync_lib.keep_mine(sync)
    assert sync["revision"] == 5
    assert sync_lib.tick(sync, data, "R", server, 100.0) and server.calls[-1][2]["json"]["revision"] == 5


def test_a_refused_save_is_not_retried_until_the_content_changes():
    sync, server, data = sync_lib.new_sync(), FakeServer(), bm.blank()
    data["summary"] = "x"
    sync_lib.observe(sync, data, "R", 0.0)
    server.fail = http_error(422, '"Too long"')
    assert not sync_lib.tick(sync, data, "R", server, 5.0)
    assert sync["status"] == "Save failed" and sync["message"] == "Too long"
    n = len(server.calls)
    sync_lib.tick(sync, data, "R", server, 50.0)
    assert len(server.calls) == n
    data["summary"] = "shorter"
    sync_lib.observe(sync, data, "R", 60.0)
    server.fail = None
    assert sync_lib.tick(sync, data, "R", server, 70.0)


def test_content_typed_during_a_save_stays_unsaved():
    sync, data = sync_lib.new_sync(), bm.blank()
    data["summary"] = "one"
    sync_lib.observe(sync, data, "R", 0.0)

    def slow(method, path, **kwargs):
        data["summary"] = "two"                  # the user keeps typing while the request is in flight
        return {"id": "d1", "revision": 1, "last_autosave_at": "t"}
    sync_lib.tick(sync, data, "R", slow, 5.0)
    assert sync_lib.is_dirty(sync, data, "R") and sync["status"] == "Unsaved changes"


# ------------------------------------------------------------------ the screen

class FakeBrowser:
    """Stands in for the page's IndexedDB: answers each command once and keeps records across 'refreshes'."""

    def __init__(self):
        self.db, self.seen, self.last = {}, set(), None

    def __call__(self, command):
        if command and command["id"] not in self.seen:
            self.seen.add(command["id"])
            op, user, data = command["op"], command["user"], True
            if op == "put":
                self.db[(user, command["record"]["local_id"])] = command["record"]
            elif op == "delete":
                self.db.pop((user, command["local_id"]), None)
            elif op in ("clear", "clear_synced"):
                self.db = {k: v for k, v in self.db.items() if k[0] != user or (op == "clear_synced" and v.get("dirty"))}
            elif op == "list":
                data = [v for k, v in self.db.items() if k[0] == user]
            elif op == "purge":
                data = 0
            self.last = {"id": command["id"], "ok": True, "data": data, "online": True}
        return self.last


class Screen:
    """AppTest wrapper whose backend is the real FastAPI app."""

    def __init__(self, monkeypatch, user="alice"):
        app.dependency_overrides[get_current_user] = lambda: user
        self.client = TestClient(app)
        self.clock = [1000.0]
        self.browser = FakeBrowser()
        self.fail = None
        monkeypatch.setattr(view, "time", types.SimpleNamespace(time=lambda: self.clock[0]))
        monkeypatch.setattr(api_client, "builder", self._builder)
        monkeypatch.setattr(api_client, "optimizer", self._optimizer)

    def _builder(self, method, path, token, timeout=60, **kwargs):
        if self.fail and method == self.fail[0]:
            raise self.fail[1]
        response = self.client.request(method, BASE + path, **kwargs)
        if response.status_code >= 400:
            raise requests.HTTPError(response=response)
        return response

    def _optimizer(self, method, path, token, **kwargs):
        response = self.client.request(method, "/api/v1/optimizer/" + path, **kwargs)
        response.raise_for_status = lambda: None
        return response

    def start(self):
        def page():
            import streamlit as st
            from frontend.views import builder, offline_ui
            st.session_state["access_token"] = "t"
            builder.render()
            offline_ui.pump()
        self.at = AppTest.from_function(page, default_timeout=30)
        self.at.session_state["ofl_send_override"] = self.browser
        self.at.run()
        assert not self.at.exception
        return self

    @property
    def gen(self):
        return self.at.session_state["bd_gen"]

    def key(self, *parts):
        return f"bd{self.gen}_" + "_".join(parts)

    def button(self, label):
        return next(b for b in self.at.button if b.label == label)

    def press(self, label):
        self.button(label).click().run()
        assert not self.at.exception, self.at.exception
        return self

    def tick(self, seconds=5):
        self.clock[0] += seconds
        self.at.run()
        assert not self.at.exception, self.at.exception

    def drafts(self):
        return self.client.get(BASE + "drafts").json()

    def status_text(self):
        return " ".join(c.value for c in self.at.caption)


def test_screen_shows_the_setup_message_when_storage_is_not_ready(monkeypatch):
    screen = Screen(monkeypatch)
    monkeypatch.setattr("backend.services.optimizer.store.SQLiteStore.missing_tables", lambda self: ["resume_drafts"],
                        raising=False)
    screen.start()
    assert any("not set up" in e.value.lower() or "migration" in e.value.lower() for e in screen.at.error)
    assert not any("resume_drafts" in e.value for e in screen.at.error)      # internals stay in the log


def test_typing_autosaves_a_draft_and_it_survives_a_page_refresh(monkeypatch):
    screen = Screen(monkeypatch).start()
    assert screen.drafts() == []
    screen.press("➕ Start a new resume")
    assert screen.drafts() == []                                   # nothing stored until something is typed
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya Sharma").run()
    screen.tick(1)
    assert screen.drafts() == [] and "Unsaved changes" in screen.status_text()
    screen.tick(5)
    drafts = screen.drafts()
    assert len(drafts) == 1 and "Saved" in screen.status_text()
    draft_id = drafts[0]["id"]
    assert screen.at.query_params["draft"] == [draft_id] or screen.at.query_params["draft"] == draft_id
    screen.tick(30)
    assert len(screen.drafts()) == 1                              # no duplicate drafts

    # "Refresh": a brand-new session that only has the URL.
    refreshed = Screen(monkeypatch)
    app.dependency_overrides[get_current_user] = lambda: "alice"
    refreshed.client = screen.client
    def page():
        import streamlit as st
        from frontend.views import builder, offline_ui
        st.session_state["access_token"] = "t"
        builder.render()
        offline_ui.pump()
    refreshed.at = AppTest.from_function(page, default_timeout=30)
    refreshed.at.session_state["ofl_send_override"] = screen.browser          # same browser, same IndexedDB
    refreshed.at.query_params["draft"] = draft_id
    refreshed.at.run()
    for _ in range(3):                      # the browser's answers re-run the page, as they do for real
        refreshed.at.run()
    assert not refreshed.at.exception
    assert refreshed.at.text_input(key=refreshed.key("contact", "name")).value == "Priya Sharma"


def test_more_than_six_jobs_can_be_added_removed_duplicated_and_reordered_without_mixing_text(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    for n in range(8):
        screen.press("➕ Add a job")
    jobs = screen.at.session_state["bd"]["experience"]
    assert len(jobs) == 8
    first, second = jobs[0]["id"], jobs[1]["id"]
    screen.at.text_input(key=screen.key(first, "title")).set_value("First job").run()
    screen.at.text_input(key=screen.key(second, "title")).set_value("Second job").run()
    next(b for b in screen.at.button if b.key == screen.key(first, "down")).click().run()
    jobs = screen.at.session_state["bd"]["experience"]
    assert [j["title"] for j in jobs[:2]] == ["Second job", "First job"]
    assert screen.at.text_input(key=screen.key(first, "title")).value == "First job"   # text followed its entry
    next(b for b in screen.at.button if b.key == screen.key(first, "dup")).click().run()
    titles = [j["title"] for j in screen.at.session_state["bd"]["experience"]]
    assert titles[:3] == ["Second job", "First job", "First job"] and len(titles) == 9
    ids = [j["id"] for j in screen.at.session_state["bd"]["experience"]]
    assert len(set(ids)) == 9
    next(b for b in screen.at.button if b.key == screen.key(second, "rm")).click().run()
    assert [j["title"] for j in screen.at.session_state["bd"]["experience"]][:2] == ["First job", "First job"]


def test_custom_section_is_added_edited_saved_and_kept_out_of_skills(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya Sharma").run()
    preset = next(s for s in screen.at.selectbox if s.key == screen.key("preset"))
    preset.select("Awards").run()
    screen.press("➕ Add section")
    section = screen.at.session_state["bd"]["custom_sections"][0]
    assert section["title"] == "Awards" and section["id"] in screen.at.session_state["bd"]["section_order"]
    screen.at.text_area(key=screen.key(section["id"], "items")).set_value("Smart India Hackathon finalist\nDean's list").run()
    screen.tick(5)
    assert screen.at.session_state["bd_sync"]["draft_id"], screen.status_text()
    draft = screen.client.get(BASE + "drafts/" + screen.at.session_state["bd_sync"]["draft_id"]).json()
    assert draft["data"]["custom_sections"][0]["items"] == ["Smart India Hackathon finalist", "Dean's list"]
    assert draft["data"]["skills"] == []
    preview = screen.client.post(BASE + "preview", json={"data": draft["data"]}).json()
    assert "Awards" in preview["text"] and "Smart India Hackathon finalist" in preview["text"]


def test_structured_dates_and_present_are_stored_as_numbers_not_text(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume").press("➕ Add a job")
    job = screen.at.session_state["bd"]["experience"][0]
    base = screen.key(job["id"], "start")
    next(s for s in screen.at.selectbox if s.key == base + "_mode").select("Month and year").run()
    next(s for s in screen.at.selectbox if s.key == base + "_month").select(3).run()
    screen.at.number_input(key=base + "_year").set_value(2022).run()
    next(c for c in screen.at.checkbox if c.key == screen.key(job["id"], "current")).check().run()
    job = screen.at.session_state["bd"]["experience"][0]
    assert job["start"]["year"] == 2022 and job["start"]["month"] == 3 and job["is_current"] is True
    assert job["end"] == bm.empty_date()


def test_save_version_then_edit_it_makes_version_two_and_leaves_version_one(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya Sharma").run()
    screen.at.text_area(key=screen.key("summary", "text")).set_value("Backend developer.").run()
    screen.at.radio(key="bd_view").set_value("Save version").run()
    screen.press("Save as new version")
    assert any("version 1" in s.value for s in screen.at.success)
    resumes = screen.client.get(BASE + "resumes").json()
    assert len(resumes) == 1 and resumes[0]["version_number"] == 1

    vid = resumes[0]["version_id"]
    assert screen.drafts() == []                                   # the finished draft is no longer "in progress"
    saved_text = screen.client.get(BASE + "resumes/" + vid).json()["text"]
    assert "Priya Sharma" in saved_text and "Backend developer." in saved_text   # exactly what was typed
    screen.press("Edit")
    assert screen.at.session_state["bd_sync"]["base_version_id"] == vid
    screen.at.text_area(key=screen.key("summary", "text")).set_value("Backend developer who ships.").run()
    screen.at.radio(key="bd_view").set_value("Save version").run()
    screen.press("Save as new version")
    resumes = screen.client.get(BASE + "resumes").json()
    assert sorted(r["version_number"] for r in resumes) == [1, 2]
    old = next(r for r in resumes if r["version_number"] == 1)
    assert "Backend developer." in screen.client.get(BASE + "resumes/" + old["version_id"]).json()["text"]
    assert "ships" not in screen.client.get(BASE + "resumes/" + old["version_id"]).json()["text"]


def test_offline_edit_shows_pending_status_and_saves_when_the_connection_returns(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.fail = ("POST", requests.ConnectionError("down"))
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya").run()
    screen.tick(5)
    assert "Offline changes pending" in screen.status_text() and screen.drafts() == []
    screen.fail = None
    screen.tick(120)
    assert len(screen.drafts()) == 1 and "Saved" in screen.status_text()


def test_leaving_with_unsaved_changes_warns_first(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.fail = ("POST", requests.ConnectionError("down"))
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya").run()
    screen.press("← Library")
    assert any("not saved yet" in w.value for w in screen.at.warning)
    screen.press("Leave without saving")
    assert screen.at.session_state["bd_mode"] == "library"


def test_optimize_hands_the_saved_version_to_the_optimizer(monkeypatch):
    screen = Screen(monkeypatch)
    created = screen.client.post(BASE + "drafts", json={"data": {"contact": {"name": "P"}, "summary": "Developer."}, "name": "R",
                                                        "client_key": "key-12345678"}).json()
    done = screen.client.post(BASE + f"drafts/{created['id']}/finalize",
                              json={"revision": created["revision"]}).json()
    screen.start()
    screen.press("Optimize")
    assert screen.at.session_state["current_view"] == "optimizer"
    assert screen.at.session_state["opt_pick"] == done["version"]["version_id"]


# ------------------------------------------------------------ offline recovery and legacy review (screen)

def test_typing_is_mirrored_to_the_browser_store_and_a_dirty_copy_is_offered_after_a_restart(monkeypatch):
    from frontend.services import builder_sync as sl
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.fail = ("POST", requests.ConnectionError("down"))
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya Sharma").run()
    screen.at.run()                                         # the browser's reply re-runs the page
    screen.tick(5)
    records = [r for r in screen.browser.db.values()]
    assert len(records) == 1 and records[0]["dirty"] and records[0]["data"]["contact"]["name"] == "Priya Sharma"
    assert "token" not in str(records[0]).lower() and records[0]["outbox"][0]["type"] == "create"

    # New browser session, same browser storage, server back.
    again = Screen(monkeypatch)
    again.browser = screen.browser
    again.start()
    for _ in range(3):
        again.at.run()
    assert any("not saved to your account yet" in w.value for w in again.at.warning)
    again.press("Restore")
    assert again.at.session_state["bd"]["contact"]["name"] == "Priya Sharma"
    again.tick(5)
    again.tick(5)
    assert len(again.drafts()) == 1 and "Saved" in again.status_text()
    assert again.drafts()[0]["name"]


def test_screen_stays_usable_and_keeps_edits_when_the_server_is_unreachable(monkeypatch):
    screen = Screen(monkeypatch)
    real = screen._builder

    def down(method, path, token, timeout=60, **kw):
        raise requests.ConnectionError("down")
    monkeypatch.setattr(api_client, "builder", down)
    screen.start()
    assert any("cannot be reached" in w.value for w in screen.at.warning)
    screen.press("➕ Start a new resume (offline)")
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Offline Person").run()
    assert screen.at.session_state["bd"]["contact"]["name"] == "Offline Person" and not screen.at.exception
    screen.tick(5)
    assert "Offline changes pending" in screen.status_text()
    monkeypatch.setattr(api_client, "builder", real)
    screen.tick(30)
    screen.tick(30)
    assert len(screen.drafts()) == 1 and "Saved" in screen.status_text()


def test_deleting_the_local_copy_keeps_it_deleted_and_leaves_the_server_draft(monkeypatch):
    screen = Screen(monkeypatch).start().press("➕ Start a new resume")
    screen.at.text_input(key=screen.key("contact", "name")).set_value("Priya").run()
    screen.at.run()
    screen.tick(5)
    assert len(screen.browser.db) == 1 and len(screen.drafts()) == 1
    screen.press("Delete local copy")
    screen.at.run()
    screen.tick(5)
    assert len(screen.browser.db) == 0 and len(screen.drafts()) == 1


def test_a_resume_rebuilt_from_text_needs_the_reviewed_box_ticked_before_it_can_be_saved(monkeypatch):
    from backend.services.optimizer import service as optimizer_service
    screen = Screen(monkeypatch)
    optimizer_service.create_original("alice", "Priya Sharma\nExperience\nHackathons\n- Won a hackathon\n", "Upload")
    screen.start()
    screen.press("Edit")
    screen.at.radio(key="bd_view").set_value("Save version").run()
    assert any("rebuilt from plain text" in w.value or "reconstructed" in w.value for w in screen.at.warning)
    save = screen.button("Save as new version")
    assert save.disabled
    next(c for c in screen.at.checkbox if "reviewed the recovered" in c.label).check().run()
    screen.press("Save as new version")
    assert any("version" in s.value for s in screen.at.success)
