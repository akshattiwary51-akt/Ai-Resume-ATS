from typing import Any, Dict

import streamlit as st


def display_recommendations(analysis: Dict[str, Any]) -> None:
    recommendations = analysis.get("recommendations") or []
    if not recommendations:
        return

    st.markdown("### 💡 Recommendations")
    if analysis.get("recommendations_summary"):
        st.caption(analysis["recommendations_summary"])
    for rec in recommendations:
        label = f"{rec.get('priority_icon', '')} {rec.get('title', 'Recommendation')}"
        with st.expander(label):
            st.write(rec.get("description", ""))
            for item in rec.get("action_items") or []:
                st.markdown(f"- {item}")
