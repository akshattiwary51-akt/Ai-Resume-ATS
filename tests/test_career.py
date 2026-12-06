"""Career tools tests: offline, SQLite in a temporary directory."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import ai_enhancer, career, groq_parser
from backend.services.skill_validator import load_raw_taxonomy

RESUME = b"""Priya Sharma
priya@example.com

Skills
Python, PostgreSQL, Git, Kubernetes

Experience
Software Engineer, Acme (Jan 2023 - Dec 2024)
- Built REST APIs using Python and PostgreSQL
"""


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    monkeypatch.setattr(ai_enhancer, "_get_client", lambda: None)
    yield
    app.dependency_overrides.clear()


def client_for(user):
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def test_every_profile_skill_exists_in_the_taxonomy():
    raw = json.dumps(load_raw_taxonomy())
    for role, skills in json.loads(career.PROFILES_PATH.read_text(encoding="utf-8")).items():
        for skill in skills:
            assert json.dumps(skill)[1:-1] in raw, (role, skill)


def test_shown_skills_outrank_listed_skills_and_weak_matches_are_hidden():
    shown = career.recommend_roles(["Docker", "Kubernetes", "Linux"], [])[0]
    listed = career.recommend_roles([], ["Docker", "Kubernetes", "Linux"])[0]
    assert shown["role"] == listed["role"] == "DevOps Engineer"
    assert shown["overlap"] > listed["overlap"]
    assert "Terraform" in shown["not_found"]
    assert career.recommend_roles(["Docker"], []) == []


def test_profile_endpoint_uses_only_resume_facts_and_enforces_ownership():
    client = client_for("alice")
    created = client.post("/api/v1/optimizer/analyze", files={"resume": ("r.txt", RESUME, "text/plain")})
    version_id = created.json()["version"]["version_id"]
    body = client.get(f"/api/v1/optimizer/versions/{version_id}/profile").json()
    assert body["candidate_name"] == "Priya Sharma"
    assert {"Python", "PostgreSQL"} <= set(body["skills_evidenced"])
    assert "Kubernetes" in body["skills_listed_only"]
    assert body["highlights"] == ["Built REST APIs using Python and PostgreSQL"]
    assert body["roles"][0]["role"]
    assert client_for("mallory").get(f"/api/v1/optimizer/versions/{version_id}/profile").status_code == 404


def test_cover_letter_reports_its_source():
    response = client_for("alice").post("/api/v1/generate-cover-letter", json={
        "candidate_name": "Priya", "skills": ["Python"], "job_title": "Developer", "company_name": "Acme"})
    assert response.json()["source"] == "deterministic"
    assert response.json()["warnings"] == []


def test_ai_cover_letter_flags_facts_the_candidate_did_not_provide(monkeypatch):
    monkeypatch.setattr(ai_enhancer, "_get_client", lambda: object())
    monkeypatch.setattr(ai_enhancer, "_call_groq", lambda *a: "Dear team, I used Python and Kubernetes "
                        "for 7 years and would love to join Acme as a Developer. " * 2)
    result = ai_enhancer.generate_cover_letter("Priya", ["Python"], [], "Developer", "Acme")
    assert result["source"] == "ai"
    assert any("Kubernetes" in w for w in result["warnings"])
    assert any("'7'" in w for w in result["warnings"])
    assert not any("Python" in w for w in result["warnings"])


def test_blank_template_downloads_in_both_formats_and_needs_no_resume():
    client = client_for("alice")
    for fmt, start in (("pdf", b"%PDF"), ("docx", b"PK")):
        for template in ("classic", "compact"):
            response = client.get(f"/api/v1/optimizer/blank-template?format={fmt}&template={template}")
            assert response.status_code == 200 and response.content.startswith(start)
    text = __import__("backend.services.optimizer.blank_template", fromlist=["BLANK"]).BLANK.to_text()
    assert "[Your Full Name]" in text and "@" not in text.replace("[email@example.com]", "")


def test_resources_page_offers_template_downloads():
    from streamlit.testing.v1 import AppTest

    def page():
        import streamlit as st
        from frontend.views import resources
        st.session_state["access_token"] = "t"
        resources.render()

    app_test = AppTest.from_function(page, default_timeout=20).run()
    assert not app_test.exception
    assert [b.label for b in app_test.button if "template" in b.label] == [
        "Prepare Classic template", "Prepare Compact template"]
