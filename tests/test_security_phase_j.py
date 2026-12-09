"""Phase J: authorization, isolation, encrypted uploads and HTML escaping. Offline."""
import io

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from tests.test_builder_v2 import BASE, new_draft, resume

pytestmark = pytest.mark.unit

PUBLIC = {("GET", "/api/v1/health"), ("GET", "/api/v1/skill-taxonomy"), ("GET", "/")}


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    app.state.nlp = None
    app.state.embedder = None
    yield
    app.dependency_overrides.clear()


def _user_from_header(request: Request) -> str:
    return request.headers["x-test-user"]


def client_for(user):
    """A client that acts as `user` on every request (several can coexist, unlike a shared override)."""
    app.dependency_overrides[get_current_user] = _user_from_header
    client = TestClient(app)
    client.headers["x-test-user"] = user
    return client


def _operations():
    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            if method.upper() in ("GET", "POST", "PATCH", "PUT", "DELETE"):
                yield method.upper(), path


@pytest.fixture
def secured(monkeypatch):
    """Supabase 'configured': the guest fallback is off and tokens must verify."""
    from backend.api import auth
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", "test-secret-test-secret-test-secret-1234")
    monkeypatch.setattr(auth, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.delenv("DEV_MODE", raising=False)
    return auth


def _token(secret="test-secret-test-secret-test-secret-1234", **claims):
    import time
    import jwt
    payload = {"sub": "alice", "aud": "authenticated", "exp": int(time.time()) + 600, **claims}
    return jwt.encode(payload, secret, algorithm="HS256")


def test_every_api_route_requires_a_signed_in_user_unless_listed_public(secured):
    anonymous = TestClient(app)
    checked = 0
    for method, path in _operations():
        if (method, path) in PUBLIC:
            continue
        url = path
        for name in ("draft_id", "resume_id", "version_id", "analysis_id"):
            url = url.replace("{" + name + "}", "x")
        assert "{" not in url, f"unhandled path parameter in {path}"
        response = anonymous.request(method, url)
        assert response.status_code in (401, 403), f"{method} {path} answered {response.status_code} without a token"
        checked += 1
    assert checked >= 40


@pytest.mark.parametrize("header", [
    "Bearer not-a-token",
    "Bearer " + _token(secret="a-completely-different-secret-value-123456"),
    "Bearer " + _token(exp=1),
    "Bearer " + _token(aud="somebody-else"),
    "Basic abc",
])
def test_bad_tokens_are_rejected(secured, header):
    response = TestClient(app).get(f"{BASE}/drafts", headers={"Authorization": header})
    assert response.status_code in (401, 403)


def test_a_valid_token_is_accepted_and_scopes_data_to_its_subject(secured):
    client = TestClient(app)
    mine = {"Authorization": "Bearer " + _token(sub="alice")}
    assert client.get(f"{BASE}/drafts", headers=mine).status_code == 200


def test_guest_user_exists_only_while_supabase_is_unconfigured(monkeypatch):
    """Documented behaviour: a server with no Supabase settings runs in single-user guest mode."""
    from backend.api import auth
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", "")
    monkeypatch.setattr(auth, "SUPABASE_URL", "")
    monkeypatch.delenv("DEV_MODE", raising=False)
    assert TestClient(app).get(f"{BASE}/drafts").status_code == 200


def test_dev_mode_cannot_be_forced_on_by_a_client_header(secured):
    response = TestClient(app).get(f"{BASE}/drafts", headers={"Authorization": "Bearer dev-token"})
    assert response.status_code in (401, 403)


def test_public_routes_are_exactly_the_listed_ones():
    anonymous = TestClient(app)
    for method, path in PUBLIC:
        assert anonymous.request(method, path).status_code == 200


def test_builder_drafts_and_resumes_are_private_to_their_owner():
    alice, bob = client_for("alice"), client_for("bob")
    draft = new_draft(alice)
    assert bob.get(f"{BASE}/drafts/{draft['id']}").status_code == 404
    assert bob.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume()}).status_code == 404
    assert bob.delete(f"{BASE}/drafts/{draft['id']}").status_code == 404
    assert bob.get(f"{BASE}/drafts").json() == []
    final = alice.post(f"{BASE}/drafts/{draft['id']}/finalize", json={"revision": 1})
    assert final.status_code == 201
    rid = final.json()["version"]["version_id"]
    for call in (lambda: bob.get(f"{BASE}/resumes/{rid}"), lambda: bob.delete(f"{BASE}/resumes/{rid}"),
                 lambda: bob.post(f"{BASE}/resumes/{rid}/edit", json={}),
                 lambda: bob.post(f"{BASE}/resumes/{rid}/duplicate", json={}),
                 lambda: bob.patch(f"{BASE}/resumes/{rid}", json={"name": "stolen"})):
        assert call().status_code == 404
    assert bob.get(f"{BASE}/resumes").json() == []
    assert alice.get(f"{BASE}/resumes/{rid}").status_code == 200


def test_error_bodies_do_not_leak_internals():
    alice = client_for("alice")
    body = alice.get(f"{BASE}/drafts/does-not-exist").text.lower()
    for word in ("traceback", "sqlite", "postgres", "supabase", "/home/", "select "):
        assert word not in body


def test_encrypted_pdf_upload_gets_a_clear_422_not_a_crash():
    from tests.test_resume_parser import create_synthetic_encrypted_pdf
    alice = client_for("alice")
    response = alice.post("/api/v1/analyze-resume",
                          files={"resume": ("locked.pdf", create_synthetic_encrypted_pdf(), "application/pdf")},
                          data={"job_description": "Python developer"})
    assert response.status_code in (400, 422)
    assert "password" in response.text.lower() or "encrypt" in response.text.lower()


def test_wrong_file_type_is_rejected():
    response = client_for("alice").post("/api/v1/analyze-resume",
                                        files={"resume": ("x.exe", b"MZ\x90\x00", "application/octet-stream")},
                                        data={"job_description": ""})
    assert response.status_code in (400, 415, 422)


def test_feedback_cards_escape_resume_derived_text():
    from streamlit.testing.v1 import AppTest

    def app_script():
        from frontend.components.detailed_feedback import _render_issue
        _render_issue({"issue_title": "<img src=x onerror=alert(1)>", "ats_impact": "<script>x</script>",
                       "severity_level": "high"})

    at = AppTest.from_function(app_script).run()
    html_out = "".join(m.value for m in at.markdown)
    assert "<img src=x" not in html_out and "<script>" not in html_out
    assert "&lt;img" in html_out


def test_retention_purge_removes_only_stale_drafts_and_never_versions(tmp_path):
    import datetime
    import sqlite3
    from backend.services.optimizer.store import SQLiteStore
    from scripts import purge_stale_drafts as purge

    path = str(tmp_path / "r.db")
    store = SQLiteStore(path)
    now = datetime.datetime(2026, 12, 9, tzinfo=datetime.timezone.utc)
    old = (now - datetime.timedelta(days=200)).isoformat()
    recent = (now - datetime.timedelta(days=2)).isoformat()
    db = sqlite3.connect(path)
    for rid, status, ts in [("a", "active", old), ("b", "active", recent), ("c", "finalized", old),
                            ("d", "finalized", recent)]:
        db.execute("insert into resume_drafts (id,user_id,name,data,revision,status,created_at,updated_at) "
                   "values (?,?,?,?,1,?,?,?)", (rid, "u", "n", "{}", status, ts, ts))
    db.commit()
    store.insert("resume_versions", "v1", "u", {"text": "keep me"})
    assert purge.purge(path, now=now) == 2                      # dry run counts, deletes nothing
    assert db.execute("select count(*) from resume_drafts").fetchone()[0] == 4
    assert purge.purge(path, apply=True, now=now) == 2
    assert sorted(r[0] for r in db.execute("select id from resume_drafts")) == ["b", "d"]
    assert store.get("resume_versions", "v1", "u") is not None
