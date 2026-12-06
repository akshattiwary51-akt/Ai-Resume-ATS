"""Dashboard: figures and charts from the signed-in user's saved analyses only."""
import altair as alt
import pandas as pd
import requests
import streamlit as st

from frontend.services import api_client, dashboard_stats
from frontend.views.history import _show_backend_error

FETCH_LIMIT = 100   # the API maximum for one page


def _go(view):
    st.session_state.current_view = view
    st.rerun()


def _trend(rows, column, label):
    """A line per analysis in date order; needs two points to mean anything."""
    points = [r for r in rows if r[column] is not None]
    if len(points) < 2:
        st.caption(f"A chart appears after two analyses with a {label.lower()}.")
        return
    frame = pd.DataFrame({"Analysis": range(1, len(points) + 1), label: [r[column] for r in points]})
    st.line_chart(frame, x="Analysis", y=label)


def render() -> None:
    st.title("📈 Dashboard")
    token = st.session_state.get("access_token")
    if not token:
        st.info("Sign in from the sidebar to see your dashboard.")
        return
    try:
        with st.spinner("Loading your analyses..."):
            history = api_client.get_history(token, FETCH_LIMIT, 0)
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return

    stats = dashboard_stats.summarize(history)
    if not stats["total"]:
        st.info("No saved analyses yet. History is saved only when the server is connected to Supabase.")
        if st.button("🎯 Analyze a resume"):
            _go("scorer")
        return

    if len(history) == FETCH_LIMIT:
        st.caption(f"Based on your newest {FETCH_LIMIT} analyses.")
    if stats["excluded_other_versions"]:
        st.caption(f"{stats['excluded_other_versions']} analyses used a different scoring version "
                   "and are left out of scores and charts.")

    cols = st.columns(4)
    cols[0].metric("Analyses saved", stats["total"])
    cols[1].metric("Latest ATS score", f"{stats['latest']:.1f}")
    cols[2].metric("Average ATS score", f"{stats['average']:.1f}")
    cols[3].metric("Highest ATS score", f"{stats['highest']:.1f}")

    rows = stats["rows"]
    files = sorted({r["file"] for r in rows})
    if len(files) > 1:
        choice = st.selectbox("Trend for", ["All resumes"] + files)
        if choice == "All resumes":
            st.caption("This mixes different resumes, so changes are not necessarily improvements.")
        else:
            rows = [r for r in rows if r["file"] == choice]

    st.subheader("ATS score over time")
    _trend(rows, "ats", "ATS score")
    st.subheader("Job match over time")
    st.caption("Only analyses with an assessable job description. Different jobs are not directly comparable.")
    _trend(rows, "job_match", "Job match")

    st.subheader("Most often missing skills")
    if stats["missing"]:
        st.caption(f"Across all {stats['with_job']} analyses with a job description. "
                   "Add a skill only if you really have it.")
        frame = pd.DataFrame(stats["missing"], columns=["Skill", "Analyses"])
        st.altair_chart(alt.Chart(frame).mark_bar().encode(
            x=alt.X("Analyses:Q", axis=alt.Axis(tickMinStep=1)),
            y=alt.Y("Skill:N", sort="-x", axis=alt.Axis(labelLimit=240))), use_container_width=True)
    else:
        st.caption("No missing skills recorded yet.")

    with st.expander("Data behind these charts"):
        st.dataframe(pd.DataFrame(rows).rename(columns={
            "date": "Date", "file": "File", "job_title": "Job title", "ats": "ATS score",
            "job_match": "Job match"}), hide_index=True)
    if st.button("📊 Open full history"):
        _go("history")
