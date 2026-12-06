import requests
import streamlit as st

from frontend.components.score_display import LEGACY_COMPONENTS
from frontend.services import api_client

PAGE_SIZE = 20


def _show_backend_error(exc: Exception) -> None:
    if isinstance(exc, requests.ConnectionError):
        st.error("Could not reach the backend. Is it running on port 8000?")
    elif isinstance(exc, requests.HTTPError) and exc.response is not None:
        st.error(f"Backend returned {exc.response.status_code}: {exc.response.text}")
    else:
        st.error(f"Unexpected error: {exc}")


def render() -> None:
    st.title("📊 Analysis History")
    st.markdown("Past analyses saved against your account.")

    access_token = st.session_state.get("access_token")
    if not access_token:
        st.warning("⚠️ Sign in from the sidebar to view your history.")
        return

    offset = st.session_state.get("history_offset", 0)
    try:
        # One extra row shows whether an older page exists.
        rows = api_client.get_history(access_token, PAGE_SIZE + 1, offset)
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return

    if not rows and offset:
        st.session_state["history_offset"] = max(0, offset - PAGE_SIZE)
        st.rerun()
    history, has_older = rows[:PAGE_SIZE], len(rows) > PAGE_SIZE

    if not history:
        st.info("No analyses yet for this account. Run a scoring on the ATS Scorer page first.")
        if st.button("🎯 Go to ATS Scorer"):
            st.session_state.current_view = "scorer"
            st.rerun()
        return

    st.markdown(f"**Showing analyses {offset + 1}–{offset + len(history)}** (newest first)")
    st.markdown("---")

    for idx, entry in enumerate(history):
        filename = entry.get("filename", "resume")
        ats_score = float(entry.get("ats_score", 0))
        created_at = entry.get("created_at", "")
        analysis = entry.get("analysis_result", {}) or {}

        component_scores = analysis.get("component_scores", {}) or {}
        jd_comparison = analysis.get("jd_comparison") or analysis.get("jd_match_analysis")

        with st.expander(f"📄 {filename} · {entry.get('job_title') or 'Resume Analysis'} — Score: {ats_score:.0f}/100 — {created_at}"):
            st.metric("Overall", f"{ats_score:.0f}/100")
            breakdown = analysis.get("score_breakdown") or []
            if breakdown:
                cols = st.columns(3)
                for i, item in enumerate(breakdown):
                    value = "n/a" if item.get("score") is None else f"{item['score']:.0f}/100"
                    cols[i % 3].metric(item["label"], value)
            else:
                st.caption("Saved with an older scoring version; not directly comparable.")
                cols = st.columns(3)
                for i, (label, key, maximum) in enumerate(LEGACY_COMPONENTS):
                    cols[i % 3].metric(label, f"{float(component_scores.get(key) or 0):.0f}/{maximum}")

            if jd_comparison and jd_comparison.get("match_percentage") is not None:
                st.markdown(f"**JD Match:** {jd_comparison['match_percentage']:.0f}%")

            entry_id = entry.get("id")
            if entry_id:
                if st.button("🗑️ Delete", key=f"delete_{idx}"):
                    try:
                        api_client.delete_history_entry(str(entry_id), access_token)
                        st.success("Deleted.")
                        st.rerun()
                    except requests.RequestException as exc:
                        _show_backend_error(exc)

    newer, older = st.columns(2)
    if newer.button("← Newer", disabled=offset == 0, use_container_width=True):
        st.session_state["history_offset"] = max(0, offset - PAGE_SIZE)
        st.rerun()
    if older.button("Older →", disabled=not has_older, use_container_width=True):
        st.session_state["history_offset"] = offset + PAGE_SIZE
        st.rerun()
