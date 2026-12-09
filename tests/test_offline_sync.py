"""Offline outbox, local records, duplicate prevention, retries and conflicts. Pure logic: no browser."""
import json

import pytest
import requests

from frontend.services import builder_model as bm, builder_sync as sl


def http_error(code, detail):
    response = requests.Response()
    response.status_code = code
    response._content = json.dumps({"detail": detail}).encode()
    return requests.HTTPError(response=response)


class Server:
    """A tiny in-memory draft API with the same rules as the real one (client_key idempotency, revision CAS)."""

    def __init__(self):
        self.drafts, self.by_key, self.calls, self.down, self.lose_reply = {}, {}, [], False, False

    def __call__(self, method, path, **kw):
        self.calls.append((method, path))
        if self.down:
            raise requests.ConnectionError("down")
        body = kw.get("json", {})
        if method == "POST":
            if body["client_key"] in self.by_key:
                return {**self.drafts[self.by_key[body["client_key"]]], "created": False}
            d = {"id": f"d{len(self.drafts) + 1}", "revision": 1, "data": body["data"], "name": body["name"],
                 "last_autosave_at": "t"}
            self.drafts[d["id"]], self.by_key[body["client_key"]] = d, d["id"]
            return self._reply({**d, "created": True})
        draft_id = path.split("/")[1]
        if method == "GET":
            return self.drafts[draft_id]
        if method == "DELETE":
            if draft_id not in self.drafts:
                raise http_error(404, "not found")
            del self.drafts[draft_id]
            return {"deleted": True}
        d = self.drafts.get(draft_id)
        if d is None:
            raise http_error(404, "not found")
        if d["revision"] != body["revision"]:
            raise http_error(409, {"code": "revision_conflict", "message": "m", "current_revision": d["revision"]})
        d.update(data=body["data"], name=body["name"], revision=d["revision"] + 1)
        return self._reply(dict(d))

    def _reply(self, value):
        if self.lose_reply:                                  # applied on the server, but the client never hears
            self.lose_reply = False
            raise requests.Timeout("lost")
        return value


def typed(text="x"):
    data = bm.blank()
    data["summary"] = text
    return data


def settle(sync, data, name, server, start=100.0):
    t = start
    for _ in range(40):
        sl.observe(sync, data, name, t)
        t += 5
        sl.tick(sync, data, name, server, t)
    return t


def test_offline_edits_become_one_pending_operation_not_a_growing_queue():
    sync, server, name = sl.new_sync(), Server(), "R"
    server.down = True
    for i in range(30):
        sl.observe(sync, typed(f"draft {i}"), name, float(i))
    assert sl.pending(sync) == 1 and sync["outbox"][0]["type"] == "create"
    assert sync["outbox"][0]["data"]["summary"] == "draft 29"


def test_whole_offline_workflow_survives_closing_the_tab():
    server, name = Server(), "Resume"
    sync, data = sl.new_sync(), typed("first")
    settle(sync, data, name, server)
    assert sync["status"] == "Saved" and len(server.drafts) == 1
    server.down = True                                          # 3. network lost
    data["summary"] = "written offline"                         # 4. keep editing
    settle(sync, data, name, server, 200.0)
    assert sync["status"] == "Offline changes pending" and sl.pending(sync) == 1
    record = json.loads(json.dumps(sl.to_record(sync, data, name)))   # 5. what IndexedDB holds when the tab closes
    assert "token" not in json.dumps(record).lower()
    restored, rdata, rname = sl.from_record(record)             # 6-7. new browser session reads it back
    assert rdata["summary"] == "written offline" and sl.pending(restored) == 1
    server.down = False                                         # 8. network returns
    settle(restored, rdata, rname, server, 1000.0)              # 9. synchronises
    assert restored["status"] == "Saved" and sl.pending(restored) == 0
    assert next(iter(server.drafts.values()))["data"]["summary"] == "written offline"   # 10. confirmed on the server
    assert len(server.drafts) == 1


def test_a_draft_created_offline_is_created_once_even_if_the_reply_is_lost():
    server, name, data = Server(), "R", typed("hello")
    sync = sl.new_sync()
    server.lose_reply = True
    settle(sync, data, name, server)
    assert len(server.drafts) == 1 and sync["status"] == "Saved"
    creates = [c for c in server.calls if c[0] == "POST"]
    assert len(creates) >= 2 and len(server.drafts) == 1       # retried with the same client key: no duplicate


def test_a_retried_update_whose_reply_was_lost_is_recognised_as_done():
    server, name, data = Server(), "R", typed("one")
    sync = sl.new_sync()
    settle(sync, data, name, server)
    data["summary"] = "two"
    server.lose_reply = True
    settle(sync, data, name, server, 500.0)
    assert sync["status"] == "Saved" and sync["conflict"] is None and sync["revision"] == 2
    assert server.drafts["d1"]["revision"] == 2                # written exactly once


def test_create_whose_reply_was_lost_then_edited_sends_the_newer_content():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("v1")
    server.lose_reply = True
    sl.observe(sync, data, name, 0.0)
    sl.tick(sync, data, name, server, 10.0)                     # created on server, reply lost
    data["summary"] = "v2"
    settle(sync, data, name, server, 20.0)
    assert len(server.drafts) == 1 and server.drafts["d1"]["data"]["summary"] == "v2"


def test_retries_are_bounded_then_stop_until_the_user_retries_and_nothing_is_lost():
    server, name, data = Server(), "R", typed("keep me")
    server.down = True
    sync = sl.new_sync()
    sl.observe(sync, data, name, 0.0)
    t = 10.0
    for _ in range(sl.MAX_ATTEMPTS + 5):
        sl.tick(sync, data, name, server, t)
        t += sl.MAX_BACKOFF + 1
    attempts = len(server.calls)
    assert attempts == sl.MAX_ATTEMPTS and sync["status"] == "Save failed" and "Retry" in sync["message"]
    assert sl.pending(sync) == 1 and sync["outbox"][0]["data"]["summary"] == "keep me"
    assert sync["outbox"][0]["last_error"]
    sl.tick(sync, data, name, server, t + 1000)
    assert len(server.calls) == attempts                       # stopped, not hammering
    server.down = False
    sl.retry_now(sync)
    sl.tick(sync, data, name, server, t + 2000)
    assert sync["status"] == "Saved" and len(server.drafts) == 1


def test_conflict_keeps_both_copies_and_never_overwrites_silently():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("base")
    settle(sync, data, name, server)
    server.drafts["d1"].update(data=typed("changed elsewhere"), revision=5)   # another device saved
    data["summary"] = "my edit"
    settle(sync, data, name, server, 300.0)
    assert sync["conflict"] == 5 and sync["status"] == "Save failed"
    assert server.drafts["d1"]["data"]["summary"] == "changed elsewhere"     # server copy untouched
    assert sync["outbox"][0]["data"]["summary"] == "my edit"                 # local copy kept
    record = sl.to_record(sync, data, name)
    again, _, _ = sl.from_record(record)
    assert again["conflict"] == 5 and again["outbox"][0]["status"] == "conflict"   # still a conflict after restart
    sl.keep_mine(sync, 5)
    settle(sync, data, name, server, 600.0)
    assert server.drafts["d1"]["data"]["summary"] == "my edit" and sync["status"] == "Saved"


def test_server_side_deletion_is_reported_and_local_copy_can_be_recreated():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("a")
    settle(sync, data, name, server)
    del server.drafts["d1"]
    data["summary"] = "b"
    settle(sync, data, name, server, 300.0)
    assert sync["conflict"] == -1 and "no longer exists" in sync["message"]
    sl.recreate(sync)
    settle(sync, data, name, server, 700.0)
    assert len(server.drafts) == 1 and next(iter(server.drafts.values()))["data"]["summary"] == "b"


def test_local_delete_while_offline_is_sent_later_and_is_idempotent():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("a")
    settle(sync, data, name, server)
    server.down = True
    sl.enqueue_delete(sync)
    sl.tick(sync, data, name, server, 900.0)
    assert sl.pending(sync) == 1 and sync["outbox"][0]["type"] == "delete"
    server.down = False
    sl.tick(sync, data, name, server, 1500.0)
    assert not server.drafts and sync["deleted"] and sl.pending(sync) == 0
    other = sl.new_sync()                                       # deleting something never sent needs no request
    sl.enqueue_delete(other)
    assert other["deleted"] and not other["outbox"]


def test_a_draft_deleted_elsewhere_counts_as_deleted():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("a")
    settle(sync, data, name, server)
    del server.drafts["d1"]
    sl.enqueue_delete(sync)
    sl.tick(sync, data, name, server, 900.0)
    assert sync["deleted"] and not sync["outbox"]


def test_large_drafts_round_trip_through_a_local_record():
    data = bm.blank()
    for i in range(100):
        job = bm.new_entry("experience")
        job.update(title=f"Role {i}", company="Ünï Corp", bullets=[f"Delivered feature {i} " + "x" * 500] * 20)
        data["experience"].append(job)
    server, name = Server(), "Big"
    server.down = True
    sync = sl.new_sync()
    sl.observe(sync, data, name, 0.0)
    record = json.loads(json.dumps(sl.to_record(sync, data, name)))
    assert len(json.dumps(record)) > 1_000_000
    assert record["outbox"][0].get("data_is_current") and "data" not in record["outbox"][0]   # stored once
    restored, rdata, _ = sl.from_record(record)
    assert rdata == data and restored["outbox"][0]["data"] == data
    server.down = False
    settle(restored, rdata, name, server)
    assert next(iter(server.drafts.values()))["data"] == data


def test_unreadable_local_records_are_rejected_not_guessed():
    with pytest.raises(ValueError):
        sl.from_record({"v": 99})
    with pytest.raises(ValueError):
        sl.from_record({"v": 1, "name": "x"})


def test_reverting_to_the_saved_content_cancels_the_pending_update():
    server, name = Server(), "R"
    sync, data = sl.new_sync(), typed("a")
    settle(sync, data, name, server)
    server.down = True
    data["summary"] = "b"
    sl.observe(sync, data, name, 1000.0)
    assert sl.pending(sync) == 1
    data["summary"] = "a"
    sl.observe(sync, data, name, 1001.0)
    assert sl.pending(sync) == 0 and sync["status"] == "Saved"


def test_merge_sections_lets_the_user_choose_per_section():
    mine, theirs = bm.blank(), bm.blank()
    mine["summary"], theirs["summary"] = "mine", "theirs"
    mine["skills"], theirs["skills"] = ["Python"], ["Go"]
    job = bm.new_entry("experience")
    theirs["experience"].append(job)
    parts = bm.diff_sections(mine, theirs)
    assert {p["key"] for p in parts} == {"summary", "skills", "experience"}
    merged = bm.merge_sections(mine, theirs, {"summary": "theirs", "skills": "mine", "experience": "theirs"})
    assert merged["summary"] == "theirs" and merged["skills"] == ["Python"] and merged["experience"] == [job]
    custom_mine = bm.new_entry("custom_sections", "Awards")
    custom_theirs = {**custom_mine, "items": ["X"]}
    mine["custom_sections"], theirs["custom_sections"] = [custom_mine], [custom_theirs]
    assert any(p["key"] == custom_mine["id"] for p in bm.diff_sections(mine, theirs))
    assert bm.merge_sections(mine, theirs, {custom_mine["id"]: "theirs"})["custom_sections"][0]["items"] == ["X"]
