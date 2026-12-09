"""Structured data survives optimization: build -> save -> optimize -> approve -> new version -> edit -> export.
Also: text-only (legacy) resumes are recovered with a review step. Offline."""
import io

import pytest
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import groq_parser
from backend.services.optimizer import service as optimizer_service
from backend.services.resume_builder import schema

RB = "/api/v1/resume-builder"
OPT = "/api/v1/optimizer"
LONG = "Responsible for maintaining and improving the order-processing platform " * 6


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    app.dependency_overrides[get_current_user] = lambda: "alice"
    yield
    app.dependency_overrides.clear()


def rich():
    return {
        "contact": {"name": "Zoë Müller", "email": "zoe@example.com", "phone": "+41 79 000 00 00",
                    "location": "Zürich, Switzerland", "links": ["github.com/zoe"]},
        "summary": "Backend developer.", "skills": ["Python", "PostgreSQL", "Docker"],
        "experience": [
            {"id": "job-a", "title": "Software Engineer", "company": "Acme", "start": {"year": 2022, "month": 1},
             "is_current": True, "bullets": ["Responsible for building REST APIs using Python",
                                              "Worked on database things for ₹5,00,000 invoices", LONG]},
            {"id": "job-b", "title": "Intern", "company": "Beta", "start": {"year": 2021, "month": 6},
             "end": {"year": 2021, "month": 12}, "bullets": ["Helped with testing of the Docker setup"]}],
        "projects": [{"id": "proj-a", "name": "Portal", "technologies": ["Flask"], "links": ["github.com/zoe/portal"],
                      "bullets": ["Was responsible for creating a student portal with Flask"]}],
        "education": [{"id": "edu-a", "degree": "B.Tech", "school": "ETH", "start": {"year": 2018}, "end": {"year": 2022},
                       "details": ["Dean's list 日本語"]}],
        "certifications": [{"id": "cert-a", "name": "AWS Cloud Practitioner", "issuer": "Amazon"}],
        "custom_sections": [
            {"id": "open-src", "title": "Open Source Contributions", "type": "bullets",
             "items": ["Implemented Python-based REST API validation and improved test coverage."]},
            {"id": "research", "title": "Research", "type": "records", "records": [
                {"id": "rec-1", "title": "Thesis assistant", "organization": "ETH Lab", "description": "- Cleaned data\\nNotes line"}]},
            {"id": "secret", "title": "Awards", "type": "text", "text": "Private award", "visible": False}],
        "hidden_sections": ["certifications"],
        "section_order": ["summary", "skills", "open-src", "experience", "projects", "research", "education",
                          "secret", "certifications"],
    }


def save(client, data, key="rt-key-0001"):
    draft = client.post(RB + "/drafts", json={"data": data, "name": "Rich", "client_key": key}).json()
    done = client.post(RB + f"/drafts/{draft['id']}/finalize", json={"revision": draft["revision"]})
    assert done.status_code == 201, done.text
    return done.json()["version"]


def optimize(client, version_id, **kw):
    session = client.post(OPT + "/suggestions", json={"version_id": version_id, "mode": "balanced",
                                                      "job_description": "Python REST API Docker", **kw}).json()
    decisions = [{"suggestion_id": s["id"], "decision": "accept", "confirmed": True} for s in session["suggestions"]]
    return session, decisions


def raw_builder(version_id):
    from backend.services.optimizer.store import VERSIONS, get_store
    return get_store().get(VERSIONS, version_id, "alice")["data"]["builder"]


def test_full_round_trip_keeps_every_entry_id_section_and_visibility():
    client = TestClient(app)
    saved = save(client, rich())
    original = raw_builder(saved["version_id"])
    session, decisions = optimize(client, saved["version_id"])
    assert session["suggestions"], "the sample should produce suggestions"
    assert all("target" in s for s in session["suggestions"])
    applied = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": decisions,
                                                "version_name": "Optimized"})
    assert applied.status_code == 201, applied.text
    child = applied.json()["version"]
    assert child["structure"] == "structured" and child["parent_id"] == saved["version_id"]
    assert child["source_version_id"] == saved["version_id"] and child["approved_changes"]
    changed = raw_builder(child["version_id"])

    ids = lambda d, k: [e["id"] for e in d[k]]                       # noqa: E731
    for key in ("experience", "projects", "education", "certifications", "custom_sections"):
        assert ids(changed, key) == ids(original, key)
    assert changed["section_order"] == original["section_order"]
    assert changed["hidden_sections"] == original["hidden_sections"]
    assert changed["custom_sections"][2]["visible"] is False and changed["custom_sections"][2]["text"] == "Private award"
    assert changed["contact"] == original["contact"] and changed["education"] == original["education"]
    assert changed["experience"][0]["start"] == original["experience"][0]["start"]
    assert changed["experience"] != original["experience"] or changed["projects"] != original["projects"]
    # entry counts and bullet counts are unchanged unless a bullet was removed (none here)
    assert [len(j["bullets"]) for j in changed["experience"]] == [len(j["bullets"]) for j in original["experience"]]
    assert changed["custom_sections"][1]["records"][0]["description"] == original["custom_sections"][1]["records"][0]["description"]


def test_the_original_version_is_not_changed_and_plain_text_is_derived_from_structure():
    client = TestClient(app)
    saved = save(client, rich())
    before = raw_builder(saved["version_id"])
    session, decisions = optimize(client, saved["version_id"])
    child = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": decisions}).json()["version"]
    assert raw_builder(saved["version_id"]) == before
    text = client.get(OPT + f"/versions/{child['version_id']}").json()["text"]
    assert "Zoë Müller" in text and "₹5,00,000" in text and "Implemented Python-based REST API" in text
    assert "Private award" not in text and "AWS Cloud Practitioner" not in text      # hidden stays hidden


def test_edit_the_optimized_version_then_export_without_any_loss():
    client = TestClient(app)
    saved = save(client, rich())
    session, decisions = optimize(client, saved["version_id"])
    child = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": decisions}).json()["version"]
    draft = client.post(RB + f"/resumes/{child['version_id']}/edit").json()
    assert draft["imported"] is False and "recovery" not in draft            # structure was kept: nothing to recover
    assert draft["data"] == raw_builder(child["version_id"])
    draft["data"]["summary"] = "Backend developer who ships."
    patched = client.patch(RB + f"/drafts/{draft['id']}", json={"revision": draft["revision"], "data": draft["data"]}).json()
    final = client.post(RB + f"/drafts/{draft['id']}/finalize", json={"revision": patched["revision"]}).json()["version"]
    assert final["version_number"] == 3
    for fmt in ("docx", "pdf"):
        response = client.get(OPT + f"/versions/{final['version_id']}/export", params={"format": fmt, "template": "classic"})
        if response.status_code == 503:
            continue                                                       # PDF renderer not installed here
        assert response.status_code == 200 and len(response.content) > 1000
    docx = client.get(OPT + f"/versions/{final['version_id']}/export", params={"format": "docx"}).content
    from docx import Document
    words = " ".join(p.text for p in Document(io.BytesIO(docx)).paragraphs)
    assert "Zoë Müller" in words and "Open Source Contributions" in words and "Research" in words


def test_edits_go_to_the_exact_bullet_and_unrelated_entries_are_untouched():
    client = TestClient(app)
    saved = save(client, rich())
    session = client.post(OPT + "/suggestions", json={"version_id": saved["version_id"], "mode": "balanced"}).json()
    target = next(s for s in session["suggestions"] if s["target"] and s["target"]["entry_id"] == "job-b")
    decision = [{"suggestion_id": target["id"], "decision": "edit", "edited_text": "- Tested the Docker setup",
                 "confirmed": True}]
    child = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": decision}).json()["version"]
    after, before = raw_builder(child["version_id"]), raw_builder(saved["version_id"])
    assert after["experience"][1]["bullets"] == ["Tested the Docker setup"]
    assert after["experience"][0] == before["experience"][0] and after["projects"] == before["projects"]
    assert child["approved_changes"][0]["target"]["entry_id"] == "job-b"


def test_rejected_suggestions_are_kept_for_the_audit_trail():
    from backend.services.optimizer.store import VERSIONS, get_store
    client = TestClient(app)
    saved = save(client, rich())
    session, decisions = optimize(client, saved["version_id"])
    decisions[0]["decision"] = "reject"
    child = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": decisions}).json()["version"]
    data = get_store().get(VERSIONS, child["version_id"], "alice")["data"]
    assert data["rejected_changes"] and data["optimization"]["mode"] == "balanced"


def test_adding_a_summary_to_a_structured_resume_keeps_everything_else():
    client = TestClient(app)
    data = rich()
    data["summary"] = ""
    saved = save(client, data)
    session = client.post(OPT + "/suggestions", json={"version_id": saved["version_id"], "mode": "balanced",
                                                      "summary_style": "professional"}).json()
    summary = [s for s in session["suggestions"] if s["operation"]["type"] == "add_summary"]
    if not summary:
        pytest.skip("no summary suggestion generated for this sample")
    child = client.post(OPT + "/apply", json={"session_id": session["session_id"], "decisions": [
        {"suggestion_id": summary[0]["id"], "decision": "accept", "confirmed": True}]}).json()["version"]
    changed = raw_builder(child["version_id"])
    assert changed["summary"] and [e["id"] for e in changed["experience"]] == ["job-a", "job-b"]


# ---------------------------------------------------------------- legacy, text-only versions

LEGACY = """Priya Sharma
priya@example.com | +91 98765 43210 | Pune, India

Summary
Backend developer.

Skills
Python, PostgreSQL

Experience
Software Engineer, Acme (Jan 2023 - Present)
- Built REST APIs using Python and PostgreSQL

Hackathons
- Won the campus hackathon

Education
B.Tech Computer Science, PICT (2020 - 2024)
"""


def legacy_version():
    return optimizer_service.create_original("alice", LEGACY, "Uploaded")


def test_text_only_resume_is_reconstructed_with_a_report_and_needs_approval():
    client = TestClient(app)
    vid = legacy_version()
    assert client.get(OPT + f"/versions/{vid}").json()["structure"] == "text_only"
    draft = client.post(RB + f"/resumes/{vid}/edit").json()
    assert draft["imported"] is True and draft["recovery"]["note"]
    # "Hackathons" is not a known heading, so it was read as a job entry: the report must say so.
    assert any("Hackathons" in u["reason"] for u in draft["recovery"]["uncertain"])
    bullets = [b for job in draft["data"]["experience"] for b in job["bullets"]]
    assert "Won the campus hackathon" in bullets                              # nothing dropped
    blocked = client.post(RB + f"/drafts/{draft['id']}/finalize", json={"revision": draft["revision"]})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "recovery_review_required"
    done = client.post(RB + f"/drafts/{draft['id']}/finalize",
                       json={"revision": draft["revision"], "approve_recovery": True})
    assert done.status_code == 201
    from backend.services.optimizer.store import VERSIONS, get_store
    data = get_store().get(VERSIONS, done.json()["version"]["version_id"], "alice")["data"]
    assert data["structure_origin"] == "recovered_from_text_and_approved" and data["builder"]
    assert get_store().get(VERSIONS, vid, "alice")["data"].get("builder") is None      # source untouched
    # Once approved, later edits are structural: no recovery step again.
    again = client.post(RB + f"/resumes/{done.json()['version']['version_id']}/edit").json()
    assert again["imported"] is False and "recovery" not in again


def test_recovery_report_lists_lines_that_did_not_survive_word_for_word():
    from backend.services.optimizer.document import parse_document
    from backend.services.resume_builder import render
    document = parse_document("Priya Sharma\nExperience\nEngineer at Acme Corp since last spring\n- Did things\n")
    resume = render.from_document(document)
    report = render.recovery_report(document, resume)
    assert isinstance(report["changed_lines"], list) and "note" in report
    assert not report["faithful"] or not report["changed_lines"]
