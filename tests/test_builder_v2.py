"""Resume Builder 2.0 backend tests. Offline: SQLite in a temporary directory, no network."""
import io

import pytest
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from backend.services.optimizer import store as store_module
from backend.services.resume_builder import render, schema

BASE = "/api/v1/resume-builder"


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    yield
    app.dependency_overrides.clear()


def client_for(user):
    app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app)


def resume(**extra):
    data = {"contact": {"name": "Priya Sharma", "email": "priya@example.com", "phone": "+91 98765 43210",
                        "location": "Pune, India", "links": ["github.com/priya"]},
            "summary": "Backend developer.", "skills": ["Python", "PostgreSQL"],
            "experience": [{"id": "job1", "title": "Software Engineer", "company": "Acme",
                            "start": {"year": 2023, "month": 1}, "is_current": True,
                            "bullets": ["Built REST APIs using Python and PostgreSQL"]}],
            "education": [{"id": "edu1", "degree": "B.Tech", "school": "PICT", "start": {"year": 2020},
                           "end": {"year": 2024}}]}
    data.update(extra)
    return data


def new_draft(client, data=None, key="client-key-0001", **extra):
    response = client.post(f"{BASE}/drafts", json={"data": data or resume(), "name": "My resume",
                                                   "client_key": key, **extra})
    assert response.status_code == 201, response.text
    return response.json()


# ------------------------------------------------------------------ drafts

def test_draft_lifecycle_create_autosave_reload_delete():
    alice = client_for("alice")
    draft = new_draft(alice)
    assert draft["revision"] == 1 and draft["created"] and draft["data"]["contact"]["name"] == "Priya Sharma"
    changed = resume(summary="Updated summary.")
    saved = alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": changed}).json()
    assert saved["revision"] == 2 and saved["unchanged"] is False
    # "after a refresh": a new client reads the same draft and finds it in the list
    again = client_for("alice").get(f"{BASE}/drafts/{draft['id']}").json()
    assert again["data"]["summary"] == "Updated summary."
    assert [d["id"] for d in client_for("alice").get(f"{BASE}/drafts").json()] == [draft["id"]]
    assert "data" not in client_for("alice").get(f"{BASE}/drafts").json()[0]
    assert alice.delete(f"{BASE}/drafts/{draft['id']}").json() == {"deleted": True}
    assert alice.get(f"{BASE}/drafts/{draft['id']}").status_code == 404


def test_repeated_create_with_same_client_key_makes_one_draft():
    alice = client_for("alice")
    first = new_draft(alice)
    second = alice.post(f"{BASE}/drafts", json={"data": resume(), "client_key": "client-key-0001"})
    assert second.status_code == 201 and second.json()["id"] == first["id"] and second.json()["created"] is False
    assert len(alice.get(f"{BASE}/drafts").json()) == 1


def test_identical_autosave_does_not_change_the_revision():
    alice = client_for("alice")
    draft = new_draft(alice)
    result = alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume()}).json()
    assert result["unchanged"] is True and result["revision"] == 1


def test_stale_revision_is_refused_and_nothing_is_overwritten():
    alice = client_for("alice")
    draft = new_draft(alice)
    assert alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume(summary="A")}).status_code == 200
    stale = alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume(summary="B")})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "revision_conflict"
    assert stale.json()["detail"]["current_revision"] == 2
    assert alice.get(f"{BASE}/drafts/{draft['id']}").json()["data"]["summary"] == "A"


def test_drafts_are_private():
    draft = new_draft(client_for("alice"))
    mallory = client_for("mallory")
    assert mallory.get(f"{BASE}/drafts/{draft['id']}").status_code == 404
    assert mallory.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume()}).status_code == 404
    assert mallory.delete(f"{BASE}/drafts/{draft['id']}").status_code == 404
    assert mallory.post(f"{BASE}/drafts/{draft['id']}/finalize", json={"revision": 1}).status_code == 404
    assert mallory.get(f"{BASE}/drafts").json() == []
    assert mallory.get(f"{BASE}/drafts/does-not-exist").status_code == 404


def test_incomplete_drafts_save_but_cannot_be_finalized():
    alice = client_for("alice")
    draft = new_draft(alice, {"contact": {"name": "", "email": "nope"}, "skills": ["Python"]})
    assert {i["path"] for i in draft["issues"]} == {"contact.name", "contact.email"}
    response = alice.post(f"{BASE}/drafts/{draft['id']}/finalize", json={"revision": 1})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_resume"
    assert alice.get(f"{BASE}/resumes").json() == []


def test_draft_preview_is_labelled_as_a_draft():
    alice = client_for("alice")
    body = alice.get(f"{BASE}/drafts/{new_draft(alice)['id']}/preview").json()
    assert "DRAFT" in body["label"] and "Priya Sharma" in body["text"]


# ------------------------------------------------------------------ versions

def finalize(client, draft, **extra):
    response = client.post(f"{BASE}/drafts/{draft['id']}/finalize", json={"revision": draft["revision"], **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_finalize_creates_a_version_and_is_idempotent():
    alice = client_for("alice")
    draft = new_draft(alice)
    first = finalize(alice, draft, change_summary="First save")
    version = first["version"]
    assert version["version_number"] == 1 and version["parent_id"] is None and version["editable_structure"]
    assert version["change_summary"] == "First save" and "Priya Sharma" in version["text"]
    again = finalize(alice, draft)
    assert again["already_saved"] is True and again["version"]["version_id"] == version["version_id"]
    assert len(alice.get(f"{BASE}/resumes").json()) == 1
    # the finalized draft is no longer listed, and cannot be autosaved over the version
    assert alice.get(f"{BASE}/drafts").json() == []
    assert alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume()}).status_code == 409


def test_editing_a_saved_resume_creates_v2_and_keeps_v1_unchanged():
    alice = client_for("alice")
    v1 = finalize(alice, new_draft(alice))["version"]
    opened = alice.post(f"{BASE}/resumes/{v1['version_id']}/edit").json()
    assert opened["base_version_id"] == v1["version_id"] and opened["data"]["experience"][0]["id"] == "job1"
    again = alice.post(f"{BASE}/resumes/{v1['version_id']}/edit").json()
    assert again["id"] == opened["id"] and again["created"] is False           # no duplicate draft
    edited = resume(summary="Edited summary.")
    edited["contact"]["name"] = "Priya S. Sharma"
    saved = alice.patch(f"{BASE}/drafts/{opened['id']}", json={"revision": 1, "data": edited}).json()
    v2 = finalize(alice, saved, change_summary="Changed name")["version"]
    assert v2["parent_id"] == v1["version_id"] and v2["version_number"] == 2
    original = alice.get(f"{BASE}/resumes/{v1['version_id']}").json()
    assert "Priya S. Sharma" not in original["text"] and "Edited summary" not in original["text"]
    assert [r["version_number"] for r in alice.get(f"{BASE}/resumes").json()] == [2, 1]


def test_uploaded_resume_can_be_edited_without_losing_a_line():
    from backend.services.optimizer import service
    text = ("Priya Sharma\npriya@example.com | +91 98765 43210 | Pune\n\nSummary\nBackend developer.\n\n"
            "Skills\nPython, Git\n\nExperience\nEngineer, Acme (Jan 2023 - Dec 2024)\n- Built APIs\n\n"
            "Education\nB.Tech, PICT (2020 - 2024)\n\nHobbies\nChess\n")
    version_id = service.create_original("alice", text, "Uploaded")
    opened = client_for("alice").post(f"{BASE}/resumes/{version_id}/edit").json()
    assert opened["imported"] is True
    job = opened["data"]["experience"][0]
    assert (job["title"], job["company"], job["bullets"]) == ("Engineer", "Acme", ["Built APIs"])
    assert job["start"] == {"year": 2023, "month": 1, "day": None, "text": None} and job["end"]["month"] == 12
    rebuilt = render.to_document(schema.BuilderResume.model_validate(opened["data"])).to_text()
    original = service.get_version("alice", version_id)["text"]
    assert sorted(rebuilt.split()) == sorted(original.split())                 # every word survives


def test_duplicate_restore_rename_and_guarded_delete():
    alice = client_for("alice")
    v1 = finalize(alice, new_draft(alice))["version"]
    copy = alice.post(f"{BASE}/resumes/{v1['version_id']}/duplicate").json()
    assert copy["name"].startswith("Copy of") and copy["parent_id"] == v1["version_id"]
    restored = alice.post(f"{BASE}/resumes/{v1['version_id']}/restore").json()
    assert restored["change_summary"] == "Restored from version 1" and restored["text"] == v1["text"]
    renamed = alice.patch(f"{BASE}/resumes/{copy['version_id']}", json={"name": "Backend CV"}).json()
    assert renamed["name"] == "Backend CV"
    assert alice.patch(f"{BASE}/resumes/{copy['version_id']}", json={"name": "  "}).status_code == 422
    blocked = alice.delete(f"{BASE}/resumes/{v1['version_id']}")
    assert blocked.status_code == 409 and "2 later version" in blocked.json()["detail"]
    assert len(alice.get(f"{BASE}/resumes").json()) == 3
    assert alice.delete(f"{BASE}/resumes/{copy['version_id']}").json() == {"deleted": 1}
    assert alice.delete(f"{BASE}/resumes/{v1['version_id']}?cascade=true").json() == {"deleted": 2}
    assert alice.get(f"{BASE}/resumes").json() == []


def test_versions_are_private_and_paginated():
    alice = client_for("alice")
    ids = [finalize(alice, new_draft(alice, key=f"client-key-{i:04d}"))["version"]["version_id"] for i in range(3)]
    assert len(alice.get(f"{BASE}/resumes?limit=2").json()) == 2 and len(alice.get(f"{BASE}/resumes?limit=2&offset=2").json()) == 1
    mallory = client_for("mallory")
    for path in ("", "/edit", "/duplicate", "/restore"):
        method = mallory.get if path == "" else mallory.post
        assert method(f"{BASE}/resumes/{ids[0]}{path}").status_code == 404
    assert mallory.delete(f"{BASE}/resumes/{ids[0]}").status_code == 404
    assert mallory.get(f"{BASE}/resumes").json() == []


# ------------------------------------------------------------------ dynamic entries and limits

def test_no_small_entry_caps_and_ids_stay_with_their_entry():
    alice = client_for("alice")
    jobs = [{"id": f"j{i}", "title": f"Role {i}", "company": f"Co {i}", "start": {"year": 2000 + i % 20}} for i in range(30)]
    projects = [{"id": f"p{i}", "name": f"Project {i}"} for i in range(25)]
    schools = [{"id": f"e{i}", "degree": f"Degree {i}", "school": "Uni"} for i in range(12)]
    draft = new_draft(alice, resume(experience=jobs, projects=projects, education=schools))
    jobs.reverse()
    del jobs[3]
    saved = alice.patch(f"{BASE}/drafts/{draft['id']}", json={"revision": 1, "data": resume(experience=jobs, projects=projects, education=schools)}).json()
    assert [j["id"] for j in saved["data"]["experience"]][:2] == ["j29", "j28"] and len(saved["data"]["experience"]) == 29
    assert saved["data"]["experience"][0]["title"] == "Role 29"


def test_backend_safety_limits_are_configurable(monkeypatch):
    alice = client_for("alice")
    monkeypatch.setenv("BUILDER_MAX_ENTRIES", "3")
    too_many = resume(projects=[{"id": f"p{i}", "name": "x"} for i in range(4)])
    response = alice.post(f"{BASE}/drafts", json={"data": too_many})
    assert response.status_code == 422 and "Too many projects" in response.json()["detail"]
    monkeypatch.setenv("BUILDER_MAX_ENTRIES", "10")
    assert alice.post(f"{BASE}/drafts", json={"data": too_many}).status_code == 201
    monkeypatch.setenv("BUILDER_MAX_LINE_CHARS", "20")
    long_bullet = resume(experience=[{"id": "a", "title": "t", "bullets": ["x" * 21]}])
    assert "longer than 20" in alice.post(f"{BASE}/drafts", json={"data": long_bullet}).json()["detail"]
    monkeypatch.setenv("BUILDER_MAX_PAYLOAD_BYTES", "2000")
    assert alice.post(f"{BASE}/drafts", json={"data": resume(summary="y" * 3000)}).status_code == 413


def test_bad_or_duplicate_ids_are_rejected():
    alice = client_for("alice")
    twin = resume(experience=[{"id": "same", "title": "A"}, {"id": "same", "title": "B"}])
    assert alice.post(f"{BASE}/drafts", json={"data": twin}).status_code == 422
    assert alice.post(f"{BASE}/drafts", json={"data": resume(experience=[{"id": "../../etc", "title": "A"}])}).status_code == 422
    clash = resume(custom_sections=[{"id": "skills", "title": "Mine"}])
    assert alice.post(f"{BASE}/drafts", json={"data": clash}).status_code == 422


def test_draft_count_is_limited(monkeypatch):
    monkeypatch.setenv("BUILDER_MAX_DRAFTS", "2")
    alice = client_for("alice")
    for i in range(2):
        new_draft(alice, key=f"client-key-{i:04d}")
    response = alice.post(f"{BASE}/drafts", json={"data": resume(), "client_key": "client-key-9999"})
    assert response.status_code == 422 and "unfinished drafts" in response.json()["detail"]


# ------------------------------------------------------------------ dates

def issues_for(**sections):
    return [i["message"] for i in schema.issues(schema.BuilderResume.model_validate(resume(**sections)))]


def test_date_rules():
    ok = {"year": 2024, "month": 8}
    assert issues_for(experience=[{"id": "a", "title": "T", "start": {"year": 2023, "month": 1}, "end": {"year": 2024, "month": 6}}]) == []
    assert any("before the start" in m for m in issues_for(experience=[{"id": "a", "title": "T", "start": ok, "end": {"year": 2023}}]))
    # current employment needs no end date and ignores a stale one
    assert issues_for(experience=[{"id": "a", "title": "T", "start": ok, "is_current": True, "end": {"year": 2001}}]) == []
    assert issues_for(experience=[{"id": "a", "title": "T"}]) == []                              # dates optional
    assert any("choose a year" in m for m in issues_for(experience=[{"id": "a", "title": "T", "start": {"month": 5}}]))
    assert any("does not exist" in m for m in issues_for(experience=[{"id": "a", "title": "T", "start": {"year": 2023, "month": 2, "day": 30}}]))
    assert issues_for(education=[{"id": "e", "degree": "B", "school": "S", "start": {"year": 2024}, "expected": {"year": 2028, "month": 5}}]) == []
    assert any("expected graduation is before" in m for m in issues_for(education=[{"id": "e", "degree": "B", "start": {"year": 2024}, "expected": {"year": 2020}}]))
    assert any("end date is before" in m for m in issues_for(certifications=[{"id": "c", "name": "N", "issued": {"year": 2024}, "expires": {"year": 2022}}]))


def test_partial_dates_are_never_completed_and_legacy_text_is_kept():
    r = schema.BuilderResume.model_validate(resume(experience=[
        {"id": "a", "title": "A", "start": {"year": 2023}, "end": {"year": 2024, "month": 5}},
        {"id": "b", "title": "B", "start": {"text": "Summer 2022"}},
        {"id": "c", "title": "C", "is_current": True, "start": {"year": 2024, "month": 8, "day": 3}}],
        education=[{"id": "e", "degree": "B.Sc", "school": "U", "expected": {"year": 2027, "month": 6}}]))
    text = render.to_document(r).to_text()
    assert "A, (2023 - May 2024)" not in text and "A (2023 - May 2024)" in text
    assert "B (Summer 2022)" in text and "C (3 Aug 2024 - Present)" in text
    assert "B.Sc, U (Expected Jun 2027)" in text
    assert render.parse_date_text("Sept 2023").month == 9 and render.parse_date_text("gibberish 12").text == "gibberish 12"
    assert schema.DateValue(year=2023).precision == "year" and schema.DateValue(year=2023, month=2).precision == "month"
    with pytest.raises(ValueError):
        schema.parse_resume(resume(experience=[{"id": "a", "title": "T", "start": {"year": 3000}}]))


# ------------------------------------------------------------------ custom sections

CUSTOM = [{"id": "vol", "title": "Volunteering", "type": "records",
           "records": [{"id": "r1", "title": "Mentor", "organization": "Java Island Cafe",
                        "start": {"year": 2022}, "description": "- Taught kids\nRan events"}]},
          {"id": "lang", "title": "Languages", "type": "text", "text": "English\nHindi"},
          {"id": "awd", "title": "Awards", "type": "bullets", "items": ["Won hackathon", "Dean's list"]}]


def test_custom_sections_render_in_order_and_hide_without_losing_data():
    r = schema.BuilderResume.model_validate(resume(custom_sections=CUSTOM,
                                                   section_order=["summary", "awd", "skills", "experience", "projects", "education", "certifications", "vol", "lang"]))
    names = [s.heading for s in render.to_document(r).sections if s.heading]
    assert names[:3] == ["Summary", "Awards", "Skills"] and names[-2:] == ["Volunteering", "Languages"]
    r.custom_sections[1].visible = False
    r.hidden_sections = ["summary"]
    shown = [s.heading for s in render.to_document(r).sections if s.heading]
    assert "Languages" not in shown and "Summary" not in shown
    assert r.custom_sections[1].text == "English\nHindi"                        # the data is still there


def test_custom_section_title_rules():
    for title in ("Technical Skills", "Experience", "Projects", ""):
        found = issues_for(custom_sections=[{"id": "x", "title": title}])
        assert any(i for i in found), title
    assert issues_for(custom_sections=[{"id": "x", "title": "Open Source Contributions"}]) == []
    assert any("two sections" in m for m in issues_for(custom_sections=[{"id": "a", "title": "Awards"}, {"id": "b", "title": "awards"}]))


def test_section_order_is_repaired_not_lost():
    r = schema.BuilderResume.model_validate(resume(custom_sections=CUSTOM, section_order=["lang", "ghost", "lang"]))
    assert r.section_order[0] == "lang" and set(r.section_order) == set(schema.STANDARD) | {"vol", "lang", "awd"}


def test_custom_sections_persist_through_save_version_edit_and_export():
    alice = client_for("alice")
    draft = new_draft(alice, resume(custom_sections=CUSTOM))
    v1 = finalize(alice, draft)["version"]
    assert "Volunteering" in v1["text"] and "- Won hackathon" in v1["text"]
    reopened = alice.post(f"{BASE}/resumes/{v1['version_id']}/edit").json()
    assert [s["id"] for s in reopened["data"]["custom_sections"]] == ["vol", "lang", "awd"]
    for fmt, magic in (("pdf", b"%PDF"), ("docx", b"PK")):
        out = alice.get(f"/api/v1/optimizer/versions/{v1['version_id']}/export?format={fmt}")
        assert out.status_code == 200 and out.content.startswith(magic)


def test_custom_section_text_is_not_mistaken_for_skills():
    from backend.services.optimizer import analysis
    r = schema.BuilderResume.model_validate(resume(skills=["Git"], custom_sections=CUSTOM))
    document = render.to_document(r)
    found = {rec["canonical"] for rec in analysis.evaluate(document.scoring_text())["validation"]["skill_records"]}
    assert "Java" not in found and "Git" in found
    assert "Java Island Cafe" in document.to_text()                               # still exported


# ------------------------------------------------------------------ database readiness

def test_missing_migration_gives_a_clear_error_without_database_details(monkeypatch, caplog):
    import httpx
    alice = client_for("alice")
    monkeypatch.setattr(config, "SUPABASE_URL", "https://x.supabase.co")
    monkeypatch.setattr(config, "SUPABASE_KEY", "service-key")

    def missing(method, url, **kw):
        raise httpx.HTTPStatusError("x", request=httpx.Request(method, url), response=httpx.Response(404, json={"code": "PGRST205"}))

    monkeypatch.setattr(store_module.httpx, "request", missing)
    state = alice.get(f"{BASE}/status").json()
    assert state["ready"] is False and "RESUME_BUILDER_DATABASE_SETUP" in state["message"]
    assert "resume_drafts" not in str(state) and "resume_drafts" in caplog.text
    response = alice.get(f"{BASE}/drafts")
    assert response.status_code == 503 and response.json()["detail"]["code"] == "schema_missing"
    assert "resume_drafts" not in response.text and "PGRST" not in response.text


def test_ready_status_and_unauthenticated_access(monkeypatch):
    from backend.api import auth
    assert client_for("alice").get(f"{BASE}/status").json()["ready"] is True
    app.dependency_overrides.clear()
    monkeypatch.delenv("DEV_MODE", raising=False)
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", "x" * 32)
    client = TestClient(app)
    for method, path in (("get", "/drafts"), ("post", "/drafts"), ("get", "/resumes"), ("get", "/status")):
        assert getattr(client, method)(BASE + path).status_code == 401
    assert client.get(BASE + "/drafts", headers={"Authorization": "Bearer forged"}).status_code == 401
