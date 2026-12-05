"""One regression test per bug fixed during the Phase 5 audit."""
import logging

import pytest
from fastapi.testclient import TestClient

from backend.api import auth
from backend.main import app
from backend.services import ai_enhancer, groq_parser
from backend.services.ats_scorer import detect_location_info
from backend.services.pdf_export import _block_all_urls
from backend.services.report_generator import generate_html_reports
from tests.test_scoring_engine import RESUME

AUTH = {"Authorization": "Bearer dev-token"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    monkeypatch.setattr(ai_enhancer, "_get_client", lambda: None)


def test_parser_without_llm_extracts_experience_projects_education():
    parsed = groq_parser.parse_resume(RESUME)
    assert parsed["experience"][0]["company"] == "Acme"
    assert parsed["experience"][0]["duration_months"] == 24
    assert parsed["projects"][0]["title"] == "Inventory Tracker"
    assert parsed["education"][0]["institution"] == "Pune University"
    assert not any("\n" in k for k in parsed["keywords"])


def test_ordinary_words_are_not_skills():
    found = groq_parser._extract_skills_deterministic(
        "R&D team. We go fast, express interest, excel at the next word.")
    assert found == []
    assert groq_parser._extract_skills_deterministic("Skills: Go, R, C++, C#") == ["C#", "C++", "Go", "R"]


def test_phone_number_is_not_a_postal_code():
    assert detect_location_info("+91 98765 43210 served 50000 users")["privacy_risk"] == "none"
    assert detect_location_info("Pune, MH 411001")["privacy_risk"] == "high"


def test_rewrite_never_invents_numbers_or_skills():
    result = ai_enhancer.rewrite_bullet_point("helped with testing the app", target_skill="Selenium")
    assert result["rewritten"] == "Contributed to testing the app."


def test_llm_rewrite_with_new_numbers_is_rejected(monkeypatch):
    monkeypatch.setattr(ai_enhancer, "_get_client", lambda: object())
    monkeypatch.setattr(ai_enhancer, "_call_groq",
                        lambda *a: '{"rewritten_bullet": "Cut test time by 40%"}')
    result = ai_enhancer.rewrite_bullet_point("helped with testing the app")
    assert "40" not in result["rewritten"]


def test_cover_letter_claims_nothing_unsupplied():
    letter = ai_enhancer.generate_cover_letter("A", [], [], "Dev", "Co")["cover_letter"]
    assert "track record" not in letter and "[add your key skills]" in letter


def test_report_html_is_escaped_and_cannot_load_resources():
    docs = generate_html_reports({"ats_score": 50, "strengths": ['<img src="file:///etc/passwd">']})
    assert "<img" not in docs["summary"]
    with pytest.raises(ValueError):
        _block_all_urls("file:///etc/passwd")


def test_pdf_failure_returns_clean_500(monkeypatch):
    def boom(_):
        raise RuntimeError("secret internal detail")
    monkeypatch.setattr("backend.services.pdf_export.generate_combined_pdf", boom)
    payload = {"ATS_score": 1, "ats_score": 1, "component_scores": {
        "formatting": 0, "content": 0, "skill_validation": 0, "ats_compatibility": 0},
        "issues_summary": [], "detailed_feedback": []}
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/api/v1/generate-pdf", json=payload, headers=AUTH)
    assert response.status_code == 500
    assert "secret" not in response.text


def test_guest_access_is_off_by_default_when_supabase_configured(monkeypatch):
    monkeypatch.delenv("DEV_MODE", raising=False)
    monkeypatch.setattr(auth, "SUPABASE_JWT_SECRET", "x" * 32)
    with TestClient(app) as client:
        assert client.get("/api/v1/history").status_code == 401
        assert client.get("/api/v1/history", headers=AUTH).status_code == 401


def test_analysis_api_is_explainable_consistent_and_private(caplog):
    files = {"resume": ("priya-sharma.txt", RESUME.encode(), "text/plain")}
    with caplog.at_level(logging.INFO, logger="ats_resume_scorer"), TestClient(app) as client:
        body = client.post("/api/v1/analyze-resume", files=files, headers=AUTH,
                           data={"job_description": "Python and Kubernetes required."}).json()
        pdf = client.post("/api/v1/generate-pdf", json=body, headers=AUTH)
    assert len(body["score_breakdown"]) == 6
    assert body["jd_comparison"]["match_percentage"] == body["job_match"]["score"] == body["keyword_match"]
    assert body["jd_comparison"]["missing_keywords"][0] == "Kubernetes"
    assert any("Job Description" in r["title"] for r in body["recommendations"])
    assert pdf.status_code in (200, 500)   # 500 only if WeasyPrint is unavailable
    for secret in ("Priya", "priya@example.com", "Backend developer building"):
        assert secret not in caplog.text


def test_history_stores_supplied_title_not_a_past_role(monkeypatch):
    import asyncio
    from backend.database import supabase_db
    sent = {}

    class FakeClient:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, headers, json):
            sent.update(json)
            class R:
                def raise_for_status(self): pass
                def json(self): return [{"id": 1}]
            return R()

    monkeypatch.setattr(supabase_db, "_get_headers", lambda: {"apikey": "test"})
    monkeypatch.setattr(supabase_db.httpx, "AsyncClient", FakeClient)
    result = {"ats_score": 70, "keyword_match": 55.0,
              "parsed_resume": {"experience": [{"job_title": "Intern"}], "_detected_sections": object()}}
    asyncio.run(supabase_db.save_analysis("u1", "r.pdf", result))
    assert sent["job_title"] == "Resume Analysis" and sent["keyword_match"] == 55.0
    assert "_detected_sections" not in sent["analysis_result"]["parsed_resume"]
    asyncio.run(supabase_db.save_analysis("u1", "r.pdf", result, job_title="Backend Developer"))
    assert sent["job_title"] == "Backend Developer"


def test_inline_headings_keep_content_and_prose_is_not_a_heading():
    from backend.services.section_detector import detect_sections
    found = detect_sections("Name\nSkills: Python, SQL\nExperience\nExperience with Docker and CI.\n")
    assert found.sections["skills"] == "Python, SQL"
    assert found.sections["experience"] == "Experience with Docker and CI."


def test_wrapped_bullets_and_two_line_headers():
    parsed = groq_parser.parse_resume_deterministic(
        "A B\nExperience\nAcme Corp, Pune\nSoftware Engineer | 06/2022 - 08/2023\n"
        "- Built APIs in Python for 20 clients\n  and maintained them across releases\n")
    assert len(parsed["experience"]) == 1
    assert parsed["experience"][0]["job_title"] == "Software Engineer"
    assert parsed["experience"][0]["company"] == "Acme Corp"
    assert parsed["experience"][0]["description"].endswith("across releases")


def test_suffixes_do_not_create_extra_skills_or_keywords():
    from backend.services.scoring_engine import parse_jd_requirements
    requirements = parse_jd_requirements("Requirements: Node.js, Next.js and Power BI.")
    assert "JavaScript" not in requirements["required_skills"]
    assert "Business Intelligence (BI)" not in requirements["required_skills"]
    assert requirements["keywords"] == []
