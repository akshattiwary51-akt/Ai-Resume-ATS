"""Career Tools: role suggestions, cover letter and interview preparation.

Resume-derived and generated text is shown with st.text / text areas so that it
is never interpreted as Markdown or HTML.
"""
import requests
import streamlit as st

from frontend.services import api_client
from frontend.views.scorer import _show_backend_error


def _try(function, *args, **kwargs):
    """Return the result, or None after showing the error."""
    try:
        return function(*args, access_token=st.session_state["access_token"], **kwargs)
    except requests.RequestException as exc:
        _show_backend_error(exc)
        return None


def _optimizer(method, path, **kwargs):
    response = _try(lambda access_token: api_client.optimizer(method, path, access_token, **kwargs))
    return None if response is None else response.json()


def _choose_resume():
    versions = _optimizer("GET", "versions")
    if versions is None:
        return None
    with st.expander("Upload a new resume", expanded=not versions):
        upload = st.file_uploader("Resume (PDF, DOCX or TXT)", type=["pdf", "docx", "txt"], key="career_file")
        st.caption("The upload is saved as a version. You can delete it under Resume Optimizer.")
        if st.button("Use this file", disabled=upload is None):
            result = _optimizer("POST", "analyze", data={"name": f"Original: {upload.name}"[:120]},
                                files={"resume": (upload.name, upload.getvalue(), upload.type)})
            if result:
                st.session_state.pop("career_version", None)
                st.rerun()
    if not versions:
        return None
    labels = {f"{v['name']} · {v['created_at'][:16].replace('T', ' ')} · {v['version_id'][:6]}":
              v["version_id"] for v in versions}
    return labels[st.selectbox("Resume to use", list(labels), key="career_version")]


def _roles(profile):
    st.caption(profile["role_note"])
    if not profile["roles"]:
        st.info("Not enough recognised skills to suggest a role (at least two must match).")
    for role in profile["roles"]:
        with st.container(border=True):
            st.markdown(f"**{role['role']}** · {role['overlap']}% skill overlap")
            st.text("\n".join([
                "Shown in your work: " + (", ".join(role["shown_in_use"]) or "none"),
                "Listed only: " + (", ".join(role["listed_only"]) or "none"),
                "Not found: " + (", ".join(role["not_found"]) or "none"),
            ]))


def _cover_letter(version_id, profile, ai_available):
    skills = profile["skills_evidenced"] + profile["skills_listed_only"]
    name = st.text_input("Your name", value=profile["candidate_name"], max_chars=80, key=f"cl_name_{version_id}")
    cols = st.columns(2)
    title = cols[0].text_input("Job title", max_chars=120, key="cl_title")
    company = cols[1].text_input("Company", max_chars=120, key="cl_company")
    chosen = st.multiselect("Skills to mention (up to 5)", skills, default=profile["skills_evidenced"][:4],
                            max_selections=5, key=f"cl_skills_{version_id}")
    highlight = st.selectbox("Example of your work", ["(none)"] + profile["highlights"],
                             index=1 if profile["highlights"] else 0, key=f"cl_highlight_{version_id}")
    jd = st.text_area("Job description (optional)", height=120, max_chars=20000, key="cl_jd")
    if ai_available:
        st.caption("An AI provider is configured: these details are sent to Groq when you generate.")
    else:
        st.caption("No AI provider is configured: the letter comes from a fixed template.")

    if st.button("Generate cover letter", type="primary"):
        if not (name.strip() and title.strip() and company.strip()):
            st.warning("Enter your name, the job title and the company.")
            return
        result = _try(api_client.generate_cover_letter, name.strip(), chosen,
                      [] if highlight == "(none)" else [highlight], title.strip(), company.strip(),
                      job_description=jd)
        if result:
            st.session_state["cl_result"] = result
            st.session_state["cl_text"] = result["cover_letter"]

    result = st.session_state.get("cl_result")
    if not result:
        return
    st.caption("Written by AI. Check every sentence before using it." if result["source"] == "ai"
               else "Built from a template. Edit it to sound like you.")
    if result["warnings"]:
        st.warning("The letter contains things you did not provide:")
        st.text("\n".join(result["warnings"]))
    text = st.text_area("Letter", height=320, key="cl_text")
    st.download_button("Download as text", text, file_name="cover_letter.txt", mime="text/plain")


def _interview(profile):
    skills = profile["skills_evidenced"] + profile["skills_listed_only"]
    title = st.text_input("Job title", max_chars=120, key="iv_title")
    chosen = st.multiselect("Skills to prepare (up to 4)", skills, default=profile["skills_evidenced"][:4],
                            max_selections=4)
    if st.button("Generate questions", type="primary"):
        result = _try(api_client.generate_interview_prep, chosen, title.strip(),
                      unvalidated_skills=profile["skills_listed_only"])
        if result:
            st.session_state["iv_result"] = result
    result = st.session_state.get("iv_result")
    if not result:
        return
    st.caption("Common practice questions built from templates, not predictions of what you will be asked.")
    lines = [f"Practice questions for {result['target_role']}", ""]
    for item in result["technical_questions"]:
        lines += [f"[{item['skill']}] {item['question']}", f"   Cover: {item['what_to_highlight']}"]
    for item in result["behavioral_questions"]:
        lines += [f"[{item['category']}] {item['question']}", f"   Tip: {item['star_framework_tip']}"]
    if result["unvalidated_skill_tips"]:
        lines += ["", "Prepare examples for these:"] + result["unvalidated_skill_tips"]
    text = "\n".join(lines)
    st.code(text, language=None, wrap_lines=True)
    st.download_button("Download questions", text, file_name="interview_prep.txt", mime="text/plain")


def render():
    st.title("🧭 Career Tools")
    if not st.session_state.get("access_token"):
        st.info("Sign in to use the career tools.")
        return
    version_id = _choose_resume()
    if not version_id:
        return
    # Results belong to one resume: drop them when it changes.
    if st.session_state.get("career_for") != version_id:
        for key in ("cl_result", "cl_text", "iv_result"):
            st.session_state.pop(key, None)
        st.session_state["career_for"] = version_id
    profile = _optimizer("GET", f"versions/{version_id}/profile")
    status = _optimizer("GET", "status")
    if profile is None or status is None:
        return
    roles, letter, interview = st.tabs(["Role suggestions", "Cover letter", "Interview prep"])
    with roles:
        _roles(profile)
    with letter:
        _cover_letter(version_id, profile, status["ai_available"])
    with interview:
        _interview(profile)
