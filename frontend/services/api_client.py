from typing import Any, Dict, List

import requests
import streamlit as st


DEFAULT_BACKEND_URL = "http://localhost:8000"


def _backend_url() -> str:
    try:
        return st.secrets["backend"]["url"]
    except (KeyError, FileNotFoundError):
        return DEFAULT_BACKEND_URL


def _auth_headers(access_token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


def health_check() -> Dict[str, Any]:
    response = requests.get(f"{_backend_url()}/api/v1/health", timeout=10)
    response.raise_for_status()
    return response.json()


def analyze_resume(
    resume_file,
    access_token: str,
    job_description: str = "",
    job_title: str = "",
) -> Dict[str, Any]:
    files = {
        "resume": (resume_file.name, resume_file.getvalue(), resume_file.type),
    }
    data = {"job_description": job_description, "job_title": job_title}
    response = requests.post(
        f"{_backend_url()}/api/v1/analyze-resume",
        files=files,
        data=data,
        headers=_auth_headers(access_token),
        timeout=180,
    )
    response.raise_for_status()
    return response.json()


def get_history(access_token: str, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
    response = requests.get(
        f"{_backend_url()}/api/v1/history",
        params={"limit": limit, "offset": offset},
        headers=_auth_headers(access_token),
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def delete_history_entry(analysis_id: str, access_token: str) -> None:
    response = requests.delete(
        f"{_backend_url()}/api/v1/history/{analysis_id}",
        headers=_auth_headers(access_token),
        timeout=30,
    )
    response.raise_for_status()


def generate_pdf(analysis_data: Dict[str, Any], access_token: str) -> bytes:
    response = requests.post(
        f"{_backend_url()}/api/v1/generate-pdf",
        json=analysis_data,
        headers=_auth_headers(access_token),
        timeout=60,
    )
    response.raise_for_status()
    return response.content


def get_history_pdf(analysis_id: str, access_token: str) -> bytes:
    response = requests.get(
        f"{_backend_url()}/api/v1/history/{analysis_id}/pdf",
        headers=_auth_headers(access_token),
        timeout=60,
    )
    response.raise_for_status()
    return response.content


def rewrite_bullet(
    bullet: str,
    target_role: str = "",
    target_skill: str = "",
    access_token: str = "dev-token",
) -> Dict[str, Any]:
    response = requests.post(
        f"{_backend_url()}/api/v1/rewrite-bullet",
        json={"bullet": bullet, "target_role": target_role, "target_skill": target_skill},
        headers=_auth_headers(access_token),
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def generate_cover_letter(
    candidate_name: str,
    skills: List[str],
    experience_highlights: List[str],
    job_title: str,
    company_name: str,
    access_token: str = "dev-token",
    job_description: str = "",
) -> Dict[str, Any]:
    payload = {
        "candidate_name": candidate_name,
        "skills": skills,
        "experience_highlights": experience_highlights,
        "job_title": job_title,
        "company_name": company_name,
        "job_description": job_description,
    }
    response = requests.post(
        f"{_backend_url()}/api/v1/generate-cover-letter",
        json=payload,
        headers=_auth_headers(access_token),
        timeout=45,
    )
    response.raise_for_status()
    return response.json()


def generate_interview_prep(
    skills: List[str],
    job_title: str = "",
    unvalidated_skills: List[str] = None,
    access_token: str = "dev-token",
) -> Dict[str, Any]:
    payload = {
        "skills": skills,
        "job_title": job_title,
        "unvalidated_skills": unvalidated_skills or [],
    }
    response = requests.post(
        f"{_backend_url()}/api/v1/interview-prep",
        json=payload,
        headers=_auth_headers(access_token),
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def get_skill_taxonomy() -> Dict[str, Any]:
    response = requests.get(f"{_backend_url()}/api/v1/skill-taxonomy", timeout=15)
    response.raise_for_status()
    return response.json()


def builder(method: str, path: str, access_token: str, timeout: int = 60, **kwargs):
    """Call a Resume Builder endpoint; returns the raw response."""
    response = requests.request(
        method,
        f"{_backend_url()}/api/v1/resume-builder/{path}",
        headers=_auth_headers(access_token),
        timeout=timeout,
        **kwargs,
    )
    response.raise_for_status()
    return response


def optimizer(method: str, path: str, access_token: str, timeout: int = 120, **kwargs):
    """Call an optimizer endpoint; returns the raw response."""
    response = requests.request(
        method,
        f"{_backend_url()}/api/v1/optimizer/{path}",
        headers=_auth_headers(access_token),
        timeout=timeout,
        **kwargs,
    )
    response.raise_for_status()
    return response
