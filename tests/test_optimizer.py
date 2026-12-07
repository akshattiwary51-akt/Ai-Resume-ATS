"""Optimizer tests: offline, no API keys, SQLite in a temporary directory."""
import io
import json

import pytest
from fastapi.testclient import TestClient

from backend.api.auth import get_current_user
from backend.core import config
from backend.main import app
from backend.services import ai_enhancer, groq_parser
from backend.services.optimizer import analysis, export, llm, rules, service, suggestions
from backend.services.optimizer.document import (
    Operation, OperationError, StaleOperationError, apply_operations, parse_document,
)
from backend.services.optimizer.fact_guard import check_facts

RESUME = """Priya Sharma
priya@example.com | +91 98765 43210
Date of Birth: 1 Jan 2001

Summary
Backend developer.

Skills: Git, python, postgres, FastAPI

Experience
Software Engineer, Acme (Jan 2023 - Dec 2024)
- worked on a backend application in order to serve the the team
- helped with testing REST APIs using python and postgres

Projects
Inventory Tracker
- Built a Dockerized FastAPI service

Education
B.Tech Computer Science, Pune University, 2022
"""
JD = "Requirements: Python, PostgreSQL, Kubernetes. 3+ years of experience. Bachelor degree."


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "opt.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    monkeypatch.setattr(ai_enhancer, "_get_client", lambda: None)
    monkeypatch.setattr(llm, "_get_client", lambda: None)


@pytest.fixture
def document():
    return parse_document(RESUME)


def generated(document, mode, jd=JD, **kwargs):
    return suggestions.generate(document, mode, jd, **kwargs)


def by_original(result, fragment):
    return next(s for s in result["suggestions"] if fragment in s["original"])


# ── document and operations ──

def test_document_keeps_every_line_and_round_trips(document):
    text = document.to_text()
    for line in RESUME.split("\n"):
        assert line.replace("Skills: ", "") in text
    assert parse_document(text) == document


def op(document, **kw):
    base = dict(op_id="1", type="replace_line", section="projects", line_index=1,
                original=document.find("projects").lines[1], new_text="- Built a FastAPI service in Docker.")
    return Operation(**{**base, **kw})


def test_apply_changes_only_the_target_and_not_the_source(document):
    before = document.model_copy(deep=True)
    changed = apply_operations(document, [op(document)])
    assert document == before
    assert changed.find("projects").lines[1] == "- Built a FastAPI service in Docker."
    assert changed.find("experience") == document.find("experience")


def test_stale_duplicate_and_invalid_operations_are_rejected(document):
    with pytest.raises(StaleOperationError):
        apply_operations(document, [op(document, original="something else")])
    with pytest.raises(StaleOperationError):
        apply_operations(document, [op(document, section="certifications")])
    with pytest.raises(OperationError):
        apply_operations(document, [op(document), op(document)])
    with pytest.raises(OperationError):
        apply_operations(document, [op(document), op(document, op_id="2")])
    for bad in ("", "two\nlines", "Skills", "x" * 601):
        with pytest.raises(OperationError):
            apply_operations(document, [op(document, new_text=bad)])
    changed = apply_operations(document, [op(document)])
    with pytest.raises(StaleOperationError):     # same operation again
        apply_operations(changed, [op(document)])


def test_all_or_nothing(document):
    before = document.model_copy(deep=True)
    with pytest.raises(StaleOperationError):
        apply_operations(document, [op(document), op(document, op_id="2", line_index=99)])
    assert document == before


def test_add_and_remove_lines_together(document):
    lines = document.find("experience").lines
    changed = apply_operations(document, [
        Operation(op_id="a", type="remove_line", section="experience", line_index=1, original=lines[1]),
        Operation(op_id="b", type="add_line", section="experience", line_index=3, new_text="- Wrote docs."),
    ])
    assert changed.find("experience").lines == [lines[0], lines[2], "- Wrote docs."]


# ── fact preservation ──

@pytest.mark.parametrize("proposed", [
    "Tested APIs, cutting bugs by 40%.", "Tested APIs for 500 users.", "Led testing of APIs.",
    "Tested APIs on Kubernetes.", "Tested APIs at Google.", "Tested APIs, improving performance.",
    "Doubled test coverage of APIs.",
])
def test_unsupported_claims_are_blocking(proposed):
    assert check_facts(proposed, "helped with testing APIs")["blocking"]


def test_new_ordinary_words_need_review():
    verdict = check_facts("Contributed to testing APIs and endpoints.", "helped with testing APIs")
    assert not verdict["blocking"] and verdict["review"] == ["endpoints"]


# ── modes and suggestions ──

def test_conservative_keeps_wording(document):
    result = generated(document, "conservative")
    line = by_original(result, "worked on")
    assert line["proposed"] == "- Worked on a backend application in order to serve the team."
    assert not any(s["section"] == "summary" for s in result["suggestions"])


def test_balanced_strengthens_without_upgrading_ownership(document):
    line = by_original(generated(document, "balanced"), "helped with")
    assert line["proposed"] == "- Contributed to testing REST APIs using Python and PostgreSQL."


def test_keyword_mode_prioritises_supported_job_skills_only(document):
    result = generated(document, "keyword")
    assert by_original(result, "Git, python")["proposed"].startswith("Python, PostgreSQL")
    assert not any("Kubernetes" in s["proposed"] for s in result["suggestions"])


@pytest.mark.parametrize("mode", suggestions.MODES)
def test_every_mode_preserves_facts_and_shape(document, mode):
    source = document.to_text()
    for s in generated(document, mode)["suggestions"]:
        assert {"id", "section", "original", "proposed", "reason", "evidence",
                "related_requirement", "review_status"} <= set(s)
        assert not check_facts(s["proposed"], source if s["section"] == "summary" else s["original"])["blocking"] \
            or s["section"] == "summary"


def test_personal_information_removal_is_only_a_suggestion(document):
    s = by_original(generated(document, "conservative"), "Date of Birth")
    assert s["operation"]["type"] == "remove_line"
    assert "Date of Birth" in document.to_text()


@pytest.mark.parametrize("style", suggestions.SUMMARY_STYLES)
def test_summary_uses_only_verified_content(document, style):
    text, evidence, _ = suggestions.build_summary(document, analysis.evaluate(document.to_text(), JD), style, JD, {})
    assert evidence and "Kubernetes" not in text and "expert" not in text.lower()
    assert "Git" not in text            # listed only, no practical evidence
    if "year" in text:
        assert "2+ years" in text       # 24 dated months, never more


def test_fresher_summary_does_not_claim_years():
    doc = parse_document("A\nSkills\nSQL\nProjects\nLibrary\n- Designed a database in SQL\n"
                         "Education\nB.Tech, XYZ College, 2025")
    text, _, _ = suggestions.build_summary(doc, analysis.evaluate(doc.to_text()), "fresher", "", {})
    assert "year" not in text and text.startswith("B.Tech candidate")


def test_every_action_is_safe():
    line = "- worked on a backend application"
    for action in rules.ACTIONS:
        proposed, _, questions = rules.rewrite(line, "balanced", {}, action=action)
        assert not check_facts(proposed, line)["blocking"], action
        assert questions


def test_requirement_statuses(document):
    found = {r["requirement"]: r["status"] for r in
             analysis.match_requirements(analysis.evaluate(document.to_text(), JD), JD)}
    assert found["Python"] == "supported"
    assert found["Kubernetes"] == "missing"
    assert found["3+ years of experience"] == "partially_supported"
    assert found["Bachelor degree."] == "cannot_assess"
    listed = parse_document("A\nSkills\nKubernetes")
    statuses = analysis.match_requirements(analysis.evaluate(listed.to_text(), JD), JD)
    assert next(r for r in statuses if r["requirement"] == "Kubernetes")["status"] == "mentioned_without_evidence"


def test_recommendations_are_unique_and_prioritised(document):
    evaluation = analysis.evaluate(document.to_text(), JD)
    recs = analysis.recommendations(document, evaluation, analysis.match_requirements(evaluation, JD))
    titles = [r["title"] for r in recs]
    assert len(titles) == len(set(titles)) and "Remove unnecessary personal information" in titles
    assert all({"severity", "impact", "effort", "related_requirement"} <= set(r) for r in recs)


def test_comparison_uses_the_scoring_engine_and_unchanged_means_equal(document):
    same = analysis.compare(document, document, JD)
    assert same["ats_before"] == same["ats_after"] and same["job_before"] == same["job_after"]
    assert same["score_changes"] == [] and not same["diff"]["added"] and not same["diff"]["modified"]
    changed = apply_operations(document, [op(document)])
    result = analysis.compare(document, changed, JD)
    assert result["ats_after"] == analysis.evaluate(changed.to_text(), JD)["scores"]["overall_score"]
    assert result["diff"]["modified"] == [{"before": "- Built a Dockerized FastAPI service",
                                           "after": "- Built a FastAPI service in Docker."}]


# ── generative provider (mocked) ──

class FakeClient:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []
        self.chat = self.completions = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        message = type("M", (), {"content": answer})
        return type("R", (), {"choices": [type("C", (), {"message": message})]})


def ai(monkeypatch, *answers):
    client = FakeClient(*answers)
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    return client


def reply(**texts):
    return json.dumps({"items": [{"id": k[1:], "text": v} for k, v in texts.items()]})


def test_ai_unavailable_is_reported(document):
    assert generated(document, "balanced", use_ai=True)["ai_status"] == "unavailable"


def test_ai_fabrication_is_discarded_and_safe_text_kept(document, monkeypatch):
    # items: 0 = summary line, 1 = "worked on", 2 = "helped with"
    client = ai(monkeypatch, reply(i1="Led a backend application used by 10000 users.",
                                   i2="Contributed to testing REST API endpoints using Python and PostgreSQL."))
    result = generated(document, "balanced", use_ai=True)
    assert result["ai_status"] == "used"
    assert not any("10000" in s["proposed"] for s in result["suggestions"])
    safe = by_original(result, "helped with")
    assert safe["source"] == "ai" and safe["review_status"] == "needs_confirmation"
    payload = client.calls[0]["messages"]
    assert "untrusted" in payload[0]["content"] and json.loads(payload[1]["content"])["items"]


def test_ai_retries_transient_errors_then_fails_gracefully(document, monkeypatch):
    class RateLimitError(Exception):
        pass
    client = ai(monkeypatch, RateLimitError(), reply(i0="ok"))
    assert llm.rewrite_items([{"id": "0", "text": "ok"}], "x", sleep=lambda s: None)["0"].text == "ok"
    assert len(client.calls) == 2
    ai(monkeypatch, "not json", "still not", "no")
    with pytest.raises(llm.ProviderError):
        llm.rewrite_items([{"id": "0", "text": "ok"}], "x", sleep=lambda s: None)
    client = ai(monkeypatch, PermissionError())
    with pytest.raises(llm.ProviderError):
        llm.rewrite_items([{"id": "0", "text": "ok"}], "x", sleep=lambda s: None)
    assert len(client.calls) == 1


# ── workflow, versions, export, API ──

AUTH = {"Authorization": "Bearer dev-token"}


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        test_client.headers.update(AUTH)
        yield test_client


def start(client, mode="balanced"):
    analyzed = client.post("/api/v1/optimizer/analyze", data={"job_description": JD},
                           files={"resume": ("r.txt", RESUME.encode(), "text/plain")})
    assert analyzed.status_code == 201, analyzed.text
    original = analyzed.json()["version"]
    session = client.post("/api/v1/optimizer/suggestions", json={
        "version_id": original["version_id"], "mode": mode, "job_description": JD,
        "target_role": "Backend Developer", "target_company": "Globex"}).json()
    return original, session


def test_full_workflow(client):
    original, session = start(client)
    accepted = by_original(session, "helped with")
    rejected = by_original(session, "worked on")
    edited = by_original(session, "Dockerized")
    body = {"session_id": session["session_id"], "decisions": [
        {"suggestion_id": accepted["id"], "decision": "accept"},
        {"suggestion_id": rejected["id"], "decision": "reject"},
        {"suggestion_id": edited["id"], "decision": "edit", "edited_text": "- Built a FastAPI service with Docker."},
    ]}
    preview = client.post("/api/v1/optimizer/preview", json=body).json()
    assert preview["changes"] == 2
    assert len(client.get("/api/v1/optimizer/versions").json()) == 1       # preview saves nothing

    applied = client.post("/api/v1/optimizer/apply", json=body)
    assert applied.status_code == 201, applied.text
    version = applied.json()["version"]
    assert version["parent_id"] == original["version_id"]
    assert (version["target_role"], version["target_company"], version["mode"]) == (
        "Backend Developer", "Globex", "balanced")
    assert accepted["proposed"] in version["text"] and "with Docker." in version["text"]
    assert rejected["original"] in version["text"] and "Date of Birth" in version["text"]   # untouched
    assert len(version["approved_changes"]) == 2
    assert version["ats_score"] == applied.json()["comparison"]["ats_after"]
    assert version["job_match_score"] == applied.json()["comparison"]["job_after"]

    assert client.post("/api/v1/optimizer/apply", json=body).status_code == 409
    back = client.post("/api/v1/optimizer/revert", json={"version_id": version["version_id"]}).json()
    assert back["text"] == original["text"]
    assert client.post("/api/v1/optimizer/revert",
                       json={"version_id": original["version_id"]}).status_code == 409
    compared = client.get("/api/v1/optimizer/compare",
                          params={"base": original["version_id"], "other": version["version_id"]}).json()
    assert len(compared["diff"]["modified"]) == 2

    for fmt in ("pdf", "docx"):
        for template in export.TEMPLATES:
            response = client.get(f"/api/v1/optimizer/versions/{version['version_id']}/export",
                                  params={"format": fmt, "template": template})
            if fmt == "pdf" and response.status_code == 500:
                pytest.skip("WeasyPrint is unavailable")
            assert response.status_code == 200
            if fmt == "pdf":
                from pypdf import PdfReader
                text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(response.content)).pages)
            else:
                from docx import Document
                text = "\n".join(p.text for p in Document(io.BytesIO(response.content)).paragraphs)
            assert "with Docker" in text and "backend application" in text and "Kubernetes" not in text

    assert client.delete(f"/api/v1/optimizer/versions/{original['version_id']}").json() == {"deleted": 2}
    assert client.get("/api/v1/optimizer/versions").json() == []


def test_edit_adding_a_missing_skill_needs_confirmation(client):
    _, session = start(client)
    target = by_original(session, "Dockerized")
    decision = {"suggestion_id": target["id"], "decision": "edit", "edited_text": "- Built a Kubernetes service."}
    body = {"session_id": session["session_id"], "decisions": [decision]}
    refused = client.post("/api/v1/optimizer/apply", json=body)
    assert refused.status_code == 422 and "Kubernetes" in refused.json()["detail"]
    decision["confirmed"] = True
    assert client.post("/api/v1/optimizer/apply", json=body).status_code == 201


def test_nothing_accepted_and_bad_input_are_rejected(client):
    _, session = start(client)
    sid = session["session_id"]
    first = session["suggestions"][0]["id"]
    post = lambda path, body: client.post(f"/api/v1/optimizer/{path}", json=body).status_code
    assert post("apply", {"session_id": sid, "decisions": [{"suggestion_id": first, "decision": "reject"}]}) == 422
    assert post("apply", {"session_id": sid, "decisions": [{"suggestion_id": "nope", "decision": "accept"}]}) == 422
    assert post("preview", {"session_id": sid, "decisions": [{"suggestion_id": first, "decision": "accept"}] * 2}) == 422
    assert post("preview", {"session_id": "missing", "decisions": []}) == 404
    assert post("suggestions", {"version_id": "x", "mode": "wild"}) == 422
    assert post("suggestions", {"version_id": "x"}) == 404
    assert post("suggestions", {"version_id": "x", "job_description": "a" * 20001}) == 422


def test_regenerate(client):
    _, session = start(client)
    target = by_original(session, "worked on")
    result = client.post("/api/v1/optimizer/regenerate", json={
        "session_id": session["session_id"], "suggestion_id": target["id"], "action": "technical"}).json()
    assert result["suggestion"]["questions"][0].startswith("Which tools")
    assert result["suggestion"]["id"] == target["id"]


def test_failed_save_can_be_retried(monkeypatch):
    version_id = service.create_original("u", RESUME)
    session = service.create_session("u", version_id, "balanced", JD, {}, False)
    decisions = [{"suggestion_id": session["suggestions"][0]["id"], "decision": "accept"}]
    from backend.services.optimizer import store
    real = store.SQLiteStore.insert

    def broken(*args, **kwargs):
        raise store.StoreError("down")
    monkeypatch.setattr(store.SQLiteStore, "insert", broken)
    with pytest.raises(store.StoreError):
        service.apply("u", session["session_id"], decisions, "")
    monkeypatch.setattr(store.SQLiteStore, "insert", real)
    assert service.apply("u", session["session_id"], decisions, "")["version"]


def test_users_cannot_reach_each_others_data(client):
    original, session = start(client)
    app.dependency_overrides[get_current_user] = lambda: "someone-else"
    try:
        vid, sid = original["version_id"], session["session_id"]
        assert client.get("/api/v1/optimizer/versions").json() == []
        assert client.get(f"/api/v1/optimizer/versions/{vid}").status_code == 404
        assert client.get(f"/api/v1/optimizer/versions/{vid}/export").status_code == 404
        assert client.delete(f"/api/v1/optimizer/versions/{vid}").status_code == 404
        assert client.post("/api/v1/optimizer/preview", json={"session_id": sid, "decisions": []}).status_code == 404
        assert client.delete("/api/v1/optimizer/data").json() == {"deleted": 0}
    finally:
        app.dependency_overrides.clear()
    assert client.get(f"/api/v1/optimizer/versions/{original['version_id']}").status_code == 200
    assert client.delete("/api/v1/optimizer/data").json() == {"deleted": 2}


def test_optimizer_requires_auth_when_configured(client, monkeypatch):
    from backend.api import auth
    monkeypatch.delenv("DEV_MODE", raising=False)
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", "x" * 32)
    client.headers.pop("Authorization")
    assert client.get("/api/v1/optimizer/versions").status_code == 401


def test_supabase_store_filters_by_user_and_reports_unreachable_storage(monkeypatch):
    from backend.services.optimizer import store
    seen = []

    def fake(method, url, **kwargs):
        seen.append(kwargs.get("params"))
        raise store.httpx.ConnectError("no network")
    monkeypatch.setattr(store.httpx, "request", fake)
    with pytest.raises(store.StoreError, match="could not be reached"):
        store.SupabaseStore("https://x.supabase.co", "k").get(store.VERSIONS, "v1", "u1")
    assert seen == [{"id": "eq.v1", "user_id": "eq.u1"}]


def test_scores_do_not_depend_on_llm_parsed_skills(monkeypatch):
    from backend.services import resume_analyzer
    baseline = resume_analyzer.analyze_full_resume(RESUME)["ats_score"]
    invented = {**groq_parser.parse_resume_deterministic(RESUME), "_parsed_by": "llm",
                "skills": ["Python", "Haskell", "Erlang", "COBOL"]}
    monkeypatch.setattr(resume_analyzer, "parse_resume", lambda text: invented)
    assert resume_analyzer.analyze_full_resume(RESUME)["ats_score"] == baseline


def test_pdf_bullets_stay_with_their_text(document):
    pytest.importorskip("weasyprint")
    from pypdf import PdfReader
    text = PdfReader(io.BytesIO(export.to_pdf(document))).pages[0].extract_text()
    assert "• helped with testing" in text


def test_contact_line_is_not_merged_into_the_name():
    doc = parse_document("Priya Sharma\npriya@example.com | +91 98765 43210\nSkills\nSQL")
    assert doc.find("header").lines == ["Priya Sharma", "priya@example.com | +91 98765 43210"]


def test_casing_does_not_rewrite_ordinary_words():
    assert rules.grammar("Shared notes with the rest of the group.", True)[0].count("REST") == 0
    assert rules.grammar("Tested rest apis.", True)[0] == "Tested REST APIs."


def test_pdf_hyperlinks_move_to_the_header_without_repeats():
    from backend.services.optimizer.document import place_links
    links = "https://github.com/priya\nhttps://example.com/p\nhttps://example.com/p"
    text = "Priya Sharma\nExperience\n- Built APIs.\nEducation\nhttps://example.com/p\n" + links
    assert place_links(text, links).split("\n") == [
        "Priya Sharma", "https://github.com/priya", "Experience", "- Built APIs.",
        "Education", "https://example.com/p"]
    assert place_links("Priya Sharma", "") == "Priya Sharma"


def test_missing_tables_give_a_setup_message_and_log_the_detail(monkeypatch, caplog):
    import httpx
    from backend.services.optimizer import store

    def fake(method, url, **kw):
        raise httpx.HTTPStatusError("x", request=httpx.Request(method, url), response=httpx.Response(404))

    monkeypatch.setattr(store.httpx, "request", fake)
    with pytest.raises(store.SchemaMissingError) as caught:
        store.SupabaseStore("https://x.supabase.co", "k").list("resume_versions", "u")
    # Users see only the setup instruction; the table and status are for the operator's log.
    assert "RESUME_BUILDER_DATABASE_SETUP" in str(caught.value) and "resume_versions" not in str(caught.value)
    assert "resume_versions" in caplog.text and "status=404" in caplog.text