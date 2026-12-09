"""Rate limits and analysis history. Offline: Supabase is replaced with a fake client."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.api import rate_limit
from backend.api.auth import get_current_user
from backend.database import supabase_db
from backend.main import app


@pytest.fixture(autouse=True)
def clean_overrides():
    yield
    app.dependency_overrides.clear()


def client_for(user):
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def interview(client):
    return client.post("/api/v1/interview-prep", json={"skills": ["Python"]})


def test_limit_is_per_user_and_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limit, "_clock", lambda: now[0])
    monkeypatch.setenv("RATE_LIMIT_AI", "2")
    alice = client_for("alice")
    assert [interview(alice).status_code for _ in range(2)] == [200, 200]
    blocked = interview(alice)
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "60"
    assert interview(client_for("bob")).status_code == 200
    now[0] += 61
    assert interview(client_for("alice")).status_code == 200


def test_zero_turns_the_limit_off(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_AI", "0")
    client = client_for("alice")
    assert all(interview(client).status_code == 200 for _ in range(25))


class FakeResponse:
    def __init__(self, rows, status):
        self.rows, self.status_code = rows, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return self.rows


def fake_supabase(monkeypatch, rows=(), status=200):
    calls = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def _send(self, url, headers, params):
            calls.append(params)
            return FakeResponse(list(rows), status)

        get = delete = _send

    monkeypatch.setattr(supabase_db, "_get_headers", lambda: {"apikey": "test"})
    monkeypatch.setattr(supabase_db.httpx, "AsyncClient", FakeClient)
    return calls


def test_history_is_paginated_and_filtered_by_owner(monkeypatch):
    calls = fake_supabase(monkeypatch, [{"id": 1, "created_at": "2026-01-01"}])
    response = client_for("alice").get("/api/v1/history?limit=5&offset=10")
    assert response.status_code == 200 and response.json()[0]["id"] == "1"
    assert calls[0]["user_id"] == "eq.alice" and calls[0]["limit"] == 5 and calls[0]["offset"] == 10
    assert client_for("alice").get("/api/v1/history?limit=1000").status_code == 422


def test_database_failure_is_not_shown_as_empty_history(monkeypatch):
    fake_supabase(monkeypatch, status=500)
    client = client_for("alice")
    assert client.get("/api/v1/history").status_code == 503
    assert client.delete("/api/v1/history/1").status_code == 503
    assert client.get("/api/v1/history/1/pdf").status_code == 503


def test_deleting_nothing_is_not_reported_as_success(monkeypatch):
    calls = fake_supabase(monkeypatch, rows=[])
    assert client_for("mallory").delete("/api/v1/history/1").status_code == 404
    assert calls[0] == {"id": "eq.1", "user_id": "eq.mallory"}


def test_malformed_id_matches_nothing(monkeypatch):
    fake_supabase(monkeypatch, status=400)
    assert asyncio.run(supabase_db.get_analysis("not-a-uuid", "alice")) is None


def history_page():
    from frontend.services import api_client
    from frontend.views import history
    import streamlit as st

    rows = [{"id": str(i), "filename": f"r{i}.pdf", "ats_score": 50} for i in range(25)]
    api_client.get_history = lambda token, limit=50, offset=0: rows[offset:offset + limit]
    st.session_state["access_token"] = "t"
    history.render()


def test_history_screen_pages_through_older_analyses(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from frontend.services import api_client

    monkeypatch.setattr(api_client, "get_history", api_client.get_history)   # restored afterwards
    app_test = AppTest.from_function(history_page).run()
    assert not app_test.exception and len(app_test.expander) == 20
    next(b for b in app_test.button if b.label.startswith("Older")).click().run()
    app_test.run()   # older Streamlit test runners keep stale elements after st.rerun
    assert not app_test.exception and len(app_test.expander) == 5


def test_shared_sqlite_store_is_enforced_across_processes(monkeypatch, tmp_path):
    """Two independent processes (simulated by a subprocess) share one budget."""
    import subprocess
    import sys
    db = tmp_path / "limits.db"
    monkeypatch.setenv("RATE_LIMIT_STORE", f"sqlite:{db}")
    monkeypatch.setenv("RATE_LIMIT_AI", "3")
    alice = client_for("alice")
    assert [interview(alice).status_code for _ in range(2)] == [200, 200]
    code = (
        "import os\n"
        "from fastapi.testclient import TestClient\n"
        "from backend.main import app\n"
        "from backend.api.auth import get_current_user\n"
        "app.dependency_overrides[get_current_user] = lambda: 'alice'\n"
        "c = TestClient(app)\n"
        "print([c.post('/api/v1/interview-prep', json={'skills': ['Python']}).status_code for _ in range(2)])\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         env={**__import__("os").environ}).stdout
    assert out.strip().endswith("[200, 429]"), out   # one request left in the shared budget, then blocked
    assert interview(alice).status_code == 429       # the parent sees the other process's request


def test_broken_shared_store_does_not_block_requests(monkeypatch, tmp_path):
    monkeypatch.setenv("RATE_LIMIT_STORE", f"sqlite:{tmp_path}")   # a directory: cannot be opened
    monkeypatch.setenv("RATE_LIMIT_AI", "1")
    client = client_for("alice")
    assert [interview(client).status_code for _ in range(3)] == [200, 200, 200]
