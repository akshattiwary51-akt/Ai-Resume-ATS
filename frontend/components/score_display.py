import html
from typing import Any, Dict, List

import streamlit as st

from frontend.components._helpers import get_score_color, get_score_emoji

# Only used for analyses saved before the backend returned `score_breakdown`.
LEGACY_COMPONENTS = [
    ("Formatting", "formatting", 20),
    ("Keywords & Skills", "keywords", 25),
    ("Content Quality", "content", 25),
    ("Skill Validation", "skill_validation", 15),
    ("ATS Compatibility", "ats_compatibility", 15),
]


def display_overall_score(analysis: Dict[str, Any]) -> None:
    """Score card. The score and interpretation come from the backend."""
    score = float(analysis.get("ATS_score", analysis.get("ats_score", 0)))
    interpretation = analysis.get("interpretation", "")
    band = analysis.get("score_band", "")
    text_color, bg_color = get_score_color(score, band)

    st.markdown("## 📊 Analysis Results")
    _, mid, _ = st.columns([1, 2, 1])
    with mid:
        st.markdown(
            f"""
            <div style="text-align:center; padding:2rem; background-color:{bg_color};
                        border-radius:15px; box-shadow:0 4px 6px rgba(0,0,0,0.1);">
                <h1 style="color:{text_color}; font-size:4.5rem; margin:0; font-weight:bold;">
                    {get_score_emoji(score, band)} {score:.0f}
                </h1>
                <h3 style="color:{text_color}; margin:0.5rem 0;">General ATS Compatibility</h3>
                <p style="color:#555; margin-top:0.5rem;">{html.escape(interpretation)}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
    if analysis.get("disclaimer"):
        st.caption(analysis["disclaimer"])
    for warning in analysis.get("privacy_warnings") or []:
        st.warning(f"Privacy: {warning}")


def _render_components(components: List[Dict[str, Any]]) -> None:
    for item in components:
        if item.get("status") != "available":
            st.markdown(f"**{item['label']}** — not assessed")
            st.caption("; ".join(item.get("evidence") or []))
            continue
        score = float(item.get("score") or 0)
        st.markdown(f"**{item['label']}** — {score:.0f}/100")
        st.progress(min(max(score / 100.0, 0.0), 1.0))
        with st.expander(
            f"Why: weight {item.get('effective_weight', 0) * 100:.0f}%, "
            f"contributes {item.get('contribution', 0):.1f} points"
        ):
            for heading, key in (("Evidence", "evidence"), ("Deductions", "deductions"),
                                 ("Suggestions", "suggestions")):
                if item.get(key):
                    st.markdown(f"**{heading}**")
                    # st.text: resume content must not be interpreted as Markdown
                    st.text("\n".join(f"• {line}" for line in item[key]))


def display_score_breakdown(analysis: Dict[str, Any]) -> None:
    st.markdown("### 📈 Score Breakdown")
    breakdown = analysis.get("score_breakdown") or []
    if breakdown:
        _render_components(breakdown)
        if analysis.get("not_assessed"):
            st.caption("Not assessed: " + " ".join(analysis["not_assessed"]))
    else:
        scores = analysis.get("component_scores") or {}
        st.caption("Saved with an older scoring version.")
        for label, key, maximum in LEGACY_COMPONENTS:
            st.markdown(f"**{label}** — {float(scores.get(key) or 0):.0f}/{maximum}")

    job = analysis.get("job_match")
    if job:
        st.markdown("### 🎯 Job Match Breakdown")
        if job.get("score") is None:
            st.info(job.get("unavailable_reason") or "Job match could not be assessed.")
        else:
            st.metric("Job match (separate from the ATS score)", f"{job['score']:.0f}/100")
        _render_components(job.get("components") or [])
