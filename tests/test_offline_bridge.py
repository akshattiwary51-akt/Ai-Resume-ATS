"""The Python side of the browser store, driven by a fake browser. The real IndexedDB is covered by the
browser test (tests/browser)."""
from frontend.services.offline_store import Bridge, user_key


class FakeBrowser:
    """Answers each command id once, like the component, and keeps records like IndexedDB."""

    def __init__(self):
        self.db, self.seen, self.last, self.log = {}, set(), None, []

    def __call__(self, command):
        if command and command["id"] not in self.seen:
            self.seen.add(command["id"])
            self.log.append((command["op"], command.get("local_id") or command.get("record", {}).get("local_id")))
            op, user = command["op"], command["user"]
            data = True
            if op == "put":
                self.db[(user, command["record"]["local_id"])] = command["record"]
            elif op == "delete":
                self.db.pop((user, command["local_id"]), None)
            elif op == "clear":
                self.db = {k: v for k, v in self.db.items() if k[0] != user}
            elif op == "list":
                data = [v for k, v in self.db.items() if k[0] == user]
            self.last = {"id": command["id"], "ok": True, "data": data, "online": True}
        return self.last


def run(bridge, times=6):
    for _ in range(times):
        bridge.pump()


def test_records_are_written_listed_and_deleted_per_user():
    browser, state = FakeBrowser(), {}
    alice = Bridge(state, "alice", browser)
    alice.put({"local_id": "a", "name": "A"})
    run(alice)
    other = Bridge({}, "bob", browser)
    other.list()
    run(other)
    assert other.state["ofl_records"] == []                          # bob never sees alice's drafts
    alice.list()
    run(alice)
    assert [r["local_id"] for r in state["ofl_records"]] == ["a"]
    alice.delete("a")
    alice.list()
    run(alice)
    assert state["ofl_records"] == [] and user_key("alice") != user_key("bob")


def test_typing_does_not_build_a_backlog_of_writes():
    browser, state = FakeBrowser(), {}
    bridge = Bridge(state, "alice", browser)
    for i in range(50):
        bridge.put({"local_id": "a", "name": f"v{i}"})
    run(bridge, 10)
    assert len([op for op in browser.log if op[0] == "put"]) <= 2        # first (already sent) + the latest
    assert next(iter(browser.db.values()))["name"] == "v49"


def test_clear_removes_only_this_users_records_and_drops_waiting_writes():
    browser, state = FakeBrowser(), {}
    alice, bob = Bridge(state, "alice", browser), Bridge({}, "bob", browser)
    alice.put({"local_id": "a"})
    bob.put({"local_id": "b"})
    run(alice)
    run(bob)
    alice.put({"local_id": "a2"})
    alice.clear()
    run(alice)
    assert ("alice" and any(k[1] == "b" for k in browser.db)) and not any(k[1].startswith("a") for k in browser.db)


def test_a_blocked_browser_store_is_reported_not_hidden():
    def refuse(command):
        return {"id": command["id"], "ok": False, "error": "SecurityError", "online": True} if command else None
    state = {}
    bridge = Bridge(state, "alice", refuse)
    bridge.put({"local_id": "a"})
    run(bridge, 3)
    assert "would not store" in state["ofl_error"]


def test_online_flag_follows_the_browser():
    state = {}
    bridge = Bridge(state, "alice", lambda c: {"id": c["id"], "ok": True, "data": [], "online": False} if c else None)
    bridge.list()
    run(bridge, 3)
    assert state["ofl_online"] is False
