"""Regression tests for the explainable scoring engine (offline, deterministic)."""
from datetime import date

import pytest

from backend.core.scoring_config import (
    DEFAULT_GENERAL_WEIGHTS, ATSScoringConfig, resolve_weights, score_band,
)
from backend.services.ats_scorer import validate_skills_with_projects
from backend.services.scoring_engine import parse_jd_requirements, score_resume
from backend.services.section_detector import detect_sections
from backend.utils.dates import total_months

TODAY = date(2026, 1, 15)
RESUME = """Priya Sharma
priya@example.com | +91 98765 43210 | linkedin.com/in/priya | github.com/priya

Summary
Backend developer building REST APIs in Python.

Skills
Python, FastAPI, PostgreSQL, Docker

Experience
Software Engineer, Acme (Jan 2023 - Dec 2024)
- Developed REST APIs using Python and FastAPI serving 5000 users
- Reduced query time by 40% by adding PostgreSQL indexes

Projects
Inventory Tracker
- Built a Dockerized FastAPI service for tracking warehouse stock

Education
B.Tech Computer Science, Pune University, 2022
"""
JD = """Backend Developer
Requirements:
Python, PostgreSQL and Kubernetes. 3+ years of experience with inventory systems.
Nice to have:
AWS
"""


def score(text=RESUME, jd=None, config=None):
    detected = detect_sections(text)
    validation = validate_skills_with_projects(
        skills=["Python", "FastAPI", "PostgreSQL", "Docker"] if text else [],
        projects=[], experience_entries=[], detected_sections=detected)
    kwargs = {"config": config} if config else {}
    return score_resume(text, validation, jd, detected, today=TODAY, **kwargs)


def test_score_is_reproducible():
    assert score(jd=JD) == score(jd=JD)


def test_contributions_sum_to_score_and_fields_present():
    result = score(jd=JD)
    for block, total in ((result["components"], result["overall_score"]),
                         (result["job_match"]["components"], result["job_match"]["score"])):
        assert sum(c["contribution"] for c in block) == pytest.approx(total, abs=0.1)
        for c in block:
            assert {"component", "score", "max_score", "weight", "contribution",
                    "status", "evidence", "deductions", "suggestions"} <= set(c)


def test_every_lost_point_has_a_reason():
    for c in score("hello world", jd=JD)["components"]:
        if c["score"] < 100:
            assert c["deductions"], c["component"]


def test_job_description_does_not_change_general_score():
    assert score(jd=JD)["overall_score"] == score()["overall_score"]
    assert score()["job_match"] is None


def test_empty_resume_scores_zero():
    result = score("")
    assert result["overall_score"] == 0
    assert all(c["score"] == 0 for c in result["components"])


def test_unavailable_component_is_not_awarded_marks():
    job = score(jd="We need Python and Docker for warehouse logistics.")["job_match"]
    experience = next(c for c in job["components"] if c["component"] == "experience_relevance")
    assert experience["status"] == "unavailable"
    assert experience["score"] is None and experience["contribution"] == 0
    assert job["weight_coverage"] == pytest.approx(0.75)


def test_no_match_score_without_recognised_jd_skills():
    job = score(jd="We want a cheerful florist for weekend arrangements.")["job_match"]
    assert job["score"] is None and job["unavailable_reason"]


def test_required_and_preferred_skills():
    req = parse_jd_requirements(JD)
    assert req["required_skills"] == ["Kubernetes", "PostgreSQL", "Python"]
    assert req["preferred_skills"] == ["Amazon Web Services (AWS)"]
    assert req["years_required"] == 3
    job = score(jd=JD)["job_match"]
    assert job["missing_skills"] == ["Kubernetes", "Amazon Web Services (AWS)"]
    skill = next(c for c in job["components"] if c["component"] == "skill_relevance")
    assert skill["score"] == pytest.approx(2 / 3.5 * 100, abs=0.1)


def test_weights_are_validated_and_normalised():
    weights = resolve_weights(DEFAULT_GENERAL_WEIGHTS, {"skill_evidence": 1.0})
    assert sum(weights.values()) == pytest.approx(1.0)
    for bad in ({"nope": 1}, {"skill_evidence": -1}, {"skill_evidence": float("nan")},
                {k: 0 for k in DEFAULT_GENERAL_WEIGHTS}):
        with pytest.raises(ValueError):
            resolve_weights(DEFAULT_GENERAL_WEIGHTS, bad)


def test_configured_weights_change_the_result():
    only_contact = {k: 0 for k in DEFAULT_GENERAL_WEIGHTS}
    only_contact["contact_completeness"] = 5
    assert score(config=ATSScoringConfig(general_weights=only_contact))["overall_score"] == 100


@pytest.mark.parametrize("value,band", [(85, "strong"), (84.9, "good"), (70, "good"),
                                        (50, "needs_work"), (49.9, "major_gaps")])
def test_band_thresholds(value, band):
    assert score_band(value)[0] == band


def test_overlapping_date_ranges_counted_once():
    assert total_months("Jan 2023 - Dec 2023\nJun 2023 - Mar 2024", TODAY) == 15
    assert total_months("no dates here", TODAY) is None
