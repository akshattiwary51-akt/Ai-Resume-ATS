"""Resume Optimizer: suggest, review, approve, version, compare, export.

Resume text is always shown with st.text / st.code / text areas so that it is
never interpreted as Markdown or HTML.
"""
import requests
import streamlit as st

from frontend.services import api_client
from frontend.views.scorer import _show_backend_error

MODES = {"Conservative": "conservative", "Balanced": "balanced", "Keyword-focused": "keyword"}
MODE_HELP = {
    "conservative": "Grammar, spelling, punctuation and personal-detail clean-up only.",
    "balanced": "Also stronger openings, tighter wording, standard skill names and a summary.",
    "keyword": "Also the job description's wording for skills you already show, and relevant skills first.",
}
STYLES = {"Automatic": None, "Professional": "professional", "Technical": "technical", "Concise": "concise",
          "Fresher-friendly": "fresher", "Experienced professional": "experienced", "Job-specific": "job_specific"}
CHOICES = ["Pending", "Accept", "Reject", "Edit"]


def _call(method, path, **kwargs):
    """Return the response, or None after showing the error."""
    try:
        return api_client.optimizer(method, path, st.session_state["access_token"], **kwargs)
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return None


def _show_comparison(comparison):
    cols = st.columns(2)
    cols[0].metric("ATS score", f"{comparison['ats_after']:.1f}",
                   f"{comparison['ats_after'] - comparison['ats_before']:+.1f} (was {comparison['ats_before']:.1f})")
    if comparison["job_after"] is not None and comparison["job_before"] is not None:
        cols[1].metric("Job match", f"{comparison['job_after']:.1f}",
                       f"{comparison['job_after'] - comparison['job_before']:+.1f} (was {comparison['job_before']:.1f})")
    else:
        cols[1].metric("Job match", "Not assessed")
    st.caption(comparison["note"])

    if comparison["score_changes"]:
        st.markdown("**Why the scores changed**")
        lines = []
        for change in comparison["score_changes"]:
            lines.append(f"{change['component']}: {change['before']} → {change['after']}")
            lines += [f"   no longer applies: {d}" for d in change["resolved"]]
            lines += [f"   now applies: {d}" for d in change["new"]]
        st.text("\n".join(lines))
    else:
        st.info("No score component changed.")

    st.text("\n".join([
        "Matched keywords: " + (", ".join(comparison["matched_before"]) or "none")
        + "  →  " + (", ".join(comparison["matched_after"]) or "none"),
        "Missing keywords: " + (", ".join(comparison["missing_before"]) or "none")
        + "  →  " + (", ".join(comparison["missing_after"]) or "none"),
        "Skill evidence gained: " + (", ".join(comparison["evidence_gained"]) or "none"),
        "Skill evidence lost: " + (", ".join(comparison["evidence_lost"]) or "none"),
    ]))
    diff = comparison["diff"]
    with st.expander(f"Differences: {len(diff['modified'])} modified, {len(diff['added'])} added, "
                     f"{len(diff['removed'])} removed, {len(diff['unchanged'])} unchanged"):
        for change in diff["modified"]:
            st.code(f"- {change['before']}\n+ {change['after']}", language="diff", wrap_lines=True)
        for line in diff["added"]:
            st.code(f"+ {line}", language="diff", wrap_lines=True)
        for line in diff["removed"]:
            st.code(f"- {line}", language="diff", wrap_lines=True)
        st.markdown("**Unchanged**")
        st.text("\n".join(diff["unchanged"]))


def _setup(status, versions):
    st.markdown("### 1. Select a resume")
    source = st.radio("Resume source", ["Upload a file", "Use a saved version"], horizontal=True,
                      key="opt_source")
    upload, version_id = None, None
    if source == "Upload a file":
        upload = st.file_uploader("Resume (PDF, DOCX or TXT)", type=["pdf", "docx", "txt"], key="opt_file")
    elif versions:
        labels = {f"{v['name']} · {v['created_at'][:16].replace('T', ' ')} · {v['version_id'][:6]}":
                  v["version_id"] for v in versions}
        pick = st.session_state.pop("opt_pick", None)       # set by the Resume Builder
        if pick:
            st.session_state["opt_saved"] = next((k for k, v in labels.items() if v == pick), next(iter(labels)))
        version_id = labels[st.selectbox("Saved version", list(labels), key="opt_saved")]
    else:
        st.info("No saved versions yet. Upload a file first.")

    st.markdown("### 2. Target job")
    cols = st.columns(2)
    role = cols[0].text_input("Target role", max_chars=120, key="opt_role")
    company = cols[1].text_input("Target company (optional)", max_chars=120, key="opt_company")
    jd = st.text_area("Job description (optional)", height=160, max_chars=20000, key="opt_jd")

    st.markdown("### 3. Mode")
    mode = MODES[st.radio("Optimization mode", list(MODES), index=1, horizontal=True, key="opt_mode")]
    st.caption(MODE_HELP[mode])
    style = STYLES[st.selectbox("Summary style", list(STYLES), disabled=mode == "conservative")]
    use_ai = st.checkbox("Also use generative AI (sends resume lines to Groq)",
                         disabled=not status["ai_available"], key="opt_ai")
    if not status["ai_available"]:
        st.caption("No AI provider is configured. Suggestions come from fixed wording rules.")

    st.markdown("### 4. Generate")
    if st.button("Generate suggestions", type="primary", use_container_width=True):
        if not upload and not version_id:
            st.warning("Choose a resume first.")
            return
        with st.spinner("Analysing and preparing suggestions..."):
            if upload:
                response = _call("POST", "analyze", data={"name": f"Original: {upload.name}"[:120]},
                                 files={"resume": (upload.name, upload.getvalue(), upload.type)})
                if response is None:
                    return
                version_id = response.json()["version"]["version_id"]
            response = _call("POST", "suggestions", json={
                "version_id": version_id, "mode": mode, "job_description": jd, "target_role": role,
                "target_company": company, "summary_style": style, "use_ai": use_ai})
        if response is not None:
            st.session_state["opt_session"] = {**response.json(), "use_ai": use_ai}
            st.session_state.pop("opt_preview", None)
            st.session_state.pop("opt_result", None)


def _review_one(session, suggestion, number):
    key = f"{session['session_id']}_{suggestion['id']}"
    removing = suggestion["operation"]["type"] == "remove_line"
    with st.container(border=True):
        st.markdown(f"**{number}. {suggestion['section'].title()}**"
                    + (" · needs your confirmation" if suggestion["review_status"] == "needs_confirmation" else "")
                    + (" · AI" if suggestion["source"] == "ai" else ""))
        left, right = st.columns(2)
        left.caption("Original")
        left.code(suggestion["original"] or "(nothing: new content)", language=None, wrap_lines=True)
        right.caption("Proposed")
        right.code("(remove this line)" if removing else suggestion["proposed"], language=None, wrap_lines=True)
        details = [f"Reason: {suggestion['reason']}"]
        if suggestion["related_requirement"]:
            details.append(f"Job requirement: {suggestion['related_requirement']}")
        details += [f"Evidence: {e}" for e in suggestion["evidence"]]
        details += [f"Question for you: {q}" for q in suggestion["questions"]]
        st.text("\n".join(details))

        choice = st.radio("Decision", CHOICES, horizontal=True, key=f"choice_{key}")
        edited, confirmed = None, False
        if choice == "Edit":
            edited = st.text_area("Your wording (one line)", value=suggestion["proposed"] or suggestion["original"],
                                  max_chars=600, key=f"edit_{key}_{hash(suggestion['proposed'])}")
        needs = suggestion["review_status"] == "needs_confirmation"
        if choice == "Edit" or (choice == "Accept" and needs):
            if needs and choice == "Accept":
                st.warning("Words not found in your original: " + ", ".join(suggestion["unverified_words"]))
            confirmed = st.checkbox("I confirm every statement here is true", key=f"confirm_{key}")

        if suggestion["operation"]["type"] == "replace_line":
            with st.expander("Regenerate"):
                action = st.selectbox("Action", st.session_state["opt_status"]["actions"],
                                      format_func=lambda a: a.replace("_", " ").capitalize(), key=f"action_{key}")
                facts = st.text_input("Extra facts (used only by AI)", max_chars=1000, key=f"facts_{key}")
                if st.button("Regenerate", key=f"regen_{key}"):
                    response = _call("POST", "regenerate", json={
                        "session_id": session["session_id"], "suggestion_id": suggestion["id"],
                        "action": action, "user_facts": facts, "use_ai": session["use_ai"]})
                    if response is not None:
                        index = next(i for i, s in enumerate(session["suggestions"]) if s["id"] == suggestion["id"])
                        session["suggestions"][index] = response.json()["suggestion"]
                        st.session_state.pop(f"choice_{key}", None)   # a new proposal needs a new decision
                        st.session_state.pop("opt_preview", None)
                        st.rerun()

    if choice == "Pending":
        return None
    return {"suggestion_id": suggestion["id"], "decision": choice.lower(),
            "edited_text": edited, "confirmed": confirmed}


def _review(session):
    st.markdown("---")
    if session["ai_status"] in ("unavailable", "failed"):
        st.warning("The AI provider was unavailable; these suggestions come from fixed rules only.")
    st.metric("Current ATS score", f"{session['ats_score']:.1f}")
    if session["job_match_score"] is not None:
        st.metric("Current job match", f"{session['job_match_score']:.1f}")

    if session["requirements"]:
        with st.expander("Job requirements", expanded=True):
            st.text("\n".join(f"[{r['status'].replace('_', ' ')}] {r['requirement']} ({r['kind']}): {r['note']}"
                              for r in session["requirements"]))
    with st.expander(f"Recommendations ({len(session['recommendations'])})"):
        st.text("\n".join(f"[{r['severity']} · effort {r['effort']} · impact {r['impact']}] "
                          f"{r['title']}: {r['detail']}" for r in session["recommendations"]))
    if session["questions"]:
        with st.expander(f"Information only you can supply ({len(session['questions'])})"):
            st.text("\n".join(f"{q['line']}\n   → {q['question']}" for q in session["questions"]))
    for note in session["notes"]:
        st.caption(note)

    st.markdown("### 5–6. Review each suggestion")
    if not session["suggestions"]:
        st.info("No safe automatic changes were found for this mode.")
        return
    st.caption("Nothing changes unless you choose Accept or Edit.")
    decisions = [d for n, s in enumerate(session["suggestions"], 1) if (d := _review_one(session, s, n))]
    chosen = sum(d["decision"] != "reject" for d in decisions)
    st.info(f"{chosen} change(s) selected.")
    body = {"session_id": session["session_id"], "decisions": decisions}

    st.markdown("### 7. Preview")
    if st.button("Preview optimized resume", use_container_width=True):
        response = _call("POST", "preview", json=body)
        if response is not None:
            st.session_state["opt_preview"] = {"body": body, **response.json()}
    preview = st.session_state.get("opt_preview")
    if preview and preview["body"] == body:
        st.code(preview["text"], language=None, wrap_lines=True)
        _show_comparison(preview["comparison"])
    elif preview:
        st.caption("Your decisions changed since the last preview.")

    st.markdown("### 8. Save as a new version")
    name = st.text_input("Version name", max_chars=120, placeholder="Backend_Developer_Resume", key="opt_name")
    if st.button("Create optimized version", type="primary", disabled=not chosen, use_container_width=True):
        response = _call("POST", "apply", json={**body, "version_name": name})
        if response is not None:
            st.session_state["opt_result"] = response.json()
            st.session_state.pop("opt_session")
            st.session_state.pop("opt_preview", None)
            # Show the new version, not whatever was selected before, in the export tab.
            st.session_state.pop("lib_version", None)
            st.session_state["lib_select"] = response.json()["version"]["version_id"]
            st.rerun()


def _library(versions, templates):
    if not versions:
        st.info("No saved versions yet.")
        return
    labels = {f"{v['name']} · ATS {v['ats_score']:.1f} · {v['version_id'][:6]}": v for v in versions}
    newest = st.session_state.pop("lib_select", None)
    if newest:
        st.session_state["lib_version"] = next(
            (k for k, v in labels.items() if v["version_id"] == newest), next(iter(labels)))
    selected = labels[st.selectbox("Version", list(labels), key="lib_version")]
    response = _call("GET", f"versions/{selected['version_id']}")
    if response is None:
        return
    version = response.json()
    st.text("\n".join([
        f"Version ID: {version['version_id']}", f"Parent: {version['parent_id'] or 'none (original)'}",
        f"Created: {version['created_at'][:19].replace('T', ' ')} UTC",
        f"Target: {version['target_role'] or '-'} / {version['target_company'] or '-'}",
        f"Mode: {version['mode'] or '-'}", f"Approved changes: {len(version['approved_changes'])}",
        f"ATS: {version['ats_score']}   Job match: {version['job_match_score'] or '-'}",
    ]))
    st.code(version["text"], language=None, wrap_lines=True)

    st.markdown("### 10. Export")
    cols = st.columns(2)
    fmt = cols[0].selectbox("Format", ["pdf", "docx"], format_func=str.upper)
    template = cols[1].selectbox("Template", templates, format_func=str.capitalize)
    wanted = (version["version_id"], fmt, template)
    if st.button("Prepare file"):
        response = _call("GET", f"versions/{version['version_id']}/export",
                         params={"format": fmt, "template": template})
        if response is not None:
            st.session_state["opt_export"] = (wanted, response.content)
            st.success("File generated and checked.")
    export = st.session_state.get("opt_export")
    if export and export[0] == wanted:
        st.download_button(f"Download {fmt.upper()}", export[1], file_name=f"resume.{fmt}")

    st.markdown("### Compare")
    others = {k: v for k, v in labels.items() if v["version_id"] != version["version_id"]}
    if others:
        base = others[st.selectbox("Compare against (shown as 'before')", list(others))]
        if st.button("Compare versions"):
            response = _call("GET", "compare", params={"base": base["version_id"], "other": version["version_id"]})
            if response is not None:
                _show_comparison(response.json())

    st.markdown("### Delete")
    if st.checkbox("Delete this version and everything made from it", key=f"del_{version['version_id']}"):
        if st.button("Delete version") and _call("DELETE", f"versions/{version['version_id']}") is not None:
            st.rerun()
    if st.checkbox("Delete ALL my optimizer data", key="del_all"):
        if st.button("Delete everything") and _call("DELETE", "data") is not None:
            for key in ("opt_session", "opt_result", "opt_preview", "opt_export"):
                st.session_state.pop(key, None)
            st.rerun()


def render() -> None:
    st.title("✨ Resume Optimizer")
    st.caption("Suggestions are never applied without your approval, and your original is never changed.")
    if not st.session_state.get("access_token"):
        st.warning("Sign in from the sidebar to use the optimizer.")
        return
    status, versions = _call("GET", "status"), None
    if status is not None:
        versions = _call("GET", "versions")
    if status is None or versions is None:
        return
    st.session_state["opt_status"], versions = status.json(), versions.json()

    optimize, library = st.tabs(["Optimize", "Versions & Export"])
    with optimize:
        result = st.session_state.get("opt_result")
        if result:
            st.success(f"Saved '{result['version']['name']}'. Export it from the Versions & Export tab.")
            st.markdown("### 9. Before and after")
            _show_comparison(result["comparison"])
            st.markdown("---")
        _setup(st.session_state["opt_status"], versions)
        if st.session_state.get("opt_session"):
            _review(st.session_state["opt_session"])
    with library:
        _library(versions, st.session_state["opt_status"]["templates"])
