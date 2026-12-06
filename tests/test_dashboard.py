"""Dashboard figures and screen. Offline; history is supplied by the test."""
from frontend.services import api_client, dashboard_stats


def entry(day, score, job=None, missing=(), version="2.0", name="a.pdf"):
    return {"created_at": f"2026-01-{day:02d}", "filename": name, "ats_score": score,
            "missing_keywords": list(missing),
            "analysis_result": {"scoring_version": version,
                                "job_match": None if job is None else {"score": job}}}


def test_empty_history_has_no_figures():
    assert dashboard_stats.summarize([]) == {"total": 0}


def test_figures_ignore_other_scoring_versions_and_order_by_date():
    stats = dashboard_stats.summarize([entry(3, 80), entry(1, 99, version=None), entry(2, 60)])
    assert (stats["total"], stats["excluded_other_versions"]) == (3, 1)
    assert (stats["latest"], stats["average"], stats["highest"]) == (80, 70, 80)
    assert [r["ats"] for r in stats["rows"]] == [60, 80]


def test_missing_skills_counted_once_per_job_analysis():
    stats = dashboard_stats.summarize([
        entry(1, 50, job=40, missing=["Docker", "docker", "AWS"]),
        entry(2, 55, job=0, missing=["Docker"]),
        entry(3, 60, missing=["Ignored without a job"])])
    assert stats["missing"] == [("Docker", 2), ("AWS", 1)]
    assert stats["with_job"] == 2
    assert [r["job_match"] for r in stats["rows"]] == [40, 0, None]


def dashboard_page(history):
    import streamlit as st
    from frontend.services import api_client
    from frontend.views import dashboard

    api_client.get_history = lambda token, limit=50, offset=0: history
    st.session_state["access_token"] = "t"
    dashboard.render()


def run_page(monkeypatch, history):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setattr(api_client, "get_history", api_client.get_history)   # restored afterwards
    app_test = AppTest.from_function(dashboard_page, args=(history,), default_timeout=20).run()
    assert not app_test.exception
    return app_test


def test_screen_shows_empty_state_without_charts(monkeypatch):
    page = run_page(monkeypatch, [])
    assert "No saved analyses" in page.info[0].value and not page.metric


def test_screen_shows_stored_figures(monkeypatch):
    page = run_page(monkeypatch, [entry(1, 50, job=40, missing=["Docker"]),
                                  entry(2, 70, job=60, name="b.pdf")])
    assert [m.value for m in page.metric] == ["2", "70.0", "60.0", "70.0"]
    page.selectbox[0].select("a.pdf").run()
    assert not page.exception
