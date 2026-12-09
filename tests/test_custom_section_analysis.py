"""Visible custom-section content counts as evidence in ATS analysis; titles, organisations, hidden and
empty sections do not. Offline."""
from backend.services.optimizer import analysis
from backend.services.resume_builder import render, schema

BASE = {"contact": {"name": "Priya Sharma", "email": "p@example.com"},
        "summary": "Developer.", "skills": ["Python"],
        "experience": [{"id": "j1", "title": "Engineer", "company": "Acme", "start": {"year": 2022, "month": 1},
                        "is_current": True, "bullets": ["Wrote internal tools and reports"]}]}


def build(**extra):
    return render.to_document(schema.parse_resume({**BASE, **extra}))


def custom(title, **fields):
    return {"id": "c1", "title": title, "type": "bullets", **fields}


def statuses(document):
    ev = analysis.evaluate(document.scoring_text())
    return {r["canonical"]: r["evidence_status"] for r in ev["validation"]["skill_records"]}, ev


def test_open_source_section_gives_project_evidence_for_python_and_rest_api():
    document = build(custom_sections=[custom("Open Source Contributions", items=[
        "Implemented Python-based REST API validation and improved test coverage."])])
    found, _ = statuses(document)
    assert found["Python"] == "supported_by_project"          # was only "listed" before
    assert any("rest" in name.lower() for name in found)


def test_content_only_in_a_custom_section_is_found_but_the_same_text_in_a_hidden_one_is_not():
    items = ["Built Docker images for the deployment pipeline"]
    shown, _ = statuses(build(custom_sections=[custom("Open Source", items=items)]))
    hidden, _ = statuses(build(custom_sections=[custom("Open Source", items=items, visible=False)]))
    assert "Docker" in shown and "Docker" not in hidden


def test_titles_and_organisations_are_not_read_as_skills():
    document = build(custom_sections=[{"id": "c1", "title": "Java Club Leadership", "type": "records", "records": [
        {"id": "r1", "title": "Treasurer", "organization": "Kubernetes Society", "description": "Kept the accounts."}]}])
    text = document.scoring_text()
    assert "Java" not in text and "Kubernetes" not in text and "Treasurer" in text
    found, _ = statuses(document)
    assert "Java" not in found and "Kubernetes" not in found


def test_empty_and_untitled_custom_sections_add_nothing():
    base = build().scoring_text()
    assert build(custom_sections=[custom("Awards", items=[])]).scoring_text() == base
    assert build(custom_sections=[custom("Awards", items=["  "])]).scoring_text() == base


def test_lines_repeated_from_a_standard_section_are_not_counted_twice():
    line = "Wrote internal tools and reports"
    text = build(custom_sections=[custom("Achievements", items=[line])]).scoring_text()
    assert text.count(line) == 1


def test_roles_are_classified_and_non_skill_sections_are_not_analysed():
    from backend.services.optimizer.analysis_text import classify_custom
    expected = {"Open Source Contributions": "projects", "Research": "research", "Publications": "publications",
                "Leadership": "leadership", "Awards": "awards", "Volunteering": "volunteering",
                "Languages": "languages", "Coursework": "coursework", "Hobbies": "personal",
                "Something Else": "other_experience"}
    assert {t: classify_custom(t) for t in expected} == expected
    document = build(custom_sections=[custom("Languages", items=["Python is not a spoken language"])])
    assert "Python is not" not in document.scoring_text()
    report = document.analysis_report()["sections"]
    assert any(r.get("role") == "languages" and r["status"] == "not_analysed" for r in report)


def test_dates_in_custom_records_do_not_change_dated_experience():
    base = analysis.evaluate(build().scoring_text())["parsed"]["_detected_sections"].get_section("experience", "")
    document = build(custom_sections=[{"id": "c1", "title": "Volunteering", "type": "records", "records": [
        {"id": "r1", "title": "Tutor", "organization": "NGO", "start": {"year": 2010, "month": 1},
         "end": {"year": 2020, "month": 1}}]}])
    after = analysis.evaluate(document.scoring_text())["parsed"]["_detected_sections"].get_section("experience", "")
    assert after == base
