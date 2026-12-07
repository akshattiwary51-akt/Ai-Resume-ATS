"""Deterministic evaluation, requirement matching, recommendations and comparison."""
import difflib
import re
from typing import Any, Dict, List, Optional

from backend.services.ats_scorer import calculate_overall_score, validate_skills_with_projects
from backend.services.groq_parser import parse_resume_deterministic
from backend.services.optimizer.document import ResumeDocument
from backend.services.scoring_engine import parse_jd_requirements
from backend.utils.dates import total_months

PERSONAL_INFO_RE = re.compile(
    r"^\W*(?:date of birth|d\.?o\.?b|marital status|gender|religion|nationality|"
    r"father'?s name|mother'?s name|passport(?: no| number)?|aadhaar|aadhar|age)\b\s*[:\-]", re.IGNORECASE)

EVIDENCED = ("supported_by_experience", "supported_by_project", "supported_by_certification")


def evaluate(text: str, jd_text: Optional[str] = None) -> Dict[str, Any]:
    """Score text with the existing engines. No LLM, no embeddings."""
    parsed = parse_resume_deterministic(text)
    sections = parsed["_detected_sections"]
    validation = validate_skills_with_projects(
        skills=parsed["skills"], projects=parsed["projects"],
        experience_entries=parsed["experience"], detected_sections=sections)
    scores = calculate_overall_score(text=text, skill_validation_results=validation,
                                     jd_text=jd_text, detected_sections=sections)
    return {"parsed": parsed, "validation": validation, "scores": scores}


def match_requirements(evaluation: Dict, jd_text: str) -> List[Dict[str, str]]:
    requirements = parse_jd_requirements(jd_text)
    status_of = {r["canonical"]: r["evidence_status"] for r in evaluation["validation"]["skill_records"]}
    out = []
    for kind in ("required", "preferred"):
        for skill in requirements[f"{kind}_skills"]:
            if status_of.get(skill) in EVIDENCED:
                status, note = "supported", "Shown in experience, projects or certifications."
            elif skill in status_of:
                status, note = "mentioned_without_evidence", (
                    f"Listed, but no experience or project shows it. If you have used {skill}, describe where.")
            else:
                status, note = "missing", (
                    f"Not found. Do not add it unless you have it; consider a course or small project using {skill}.")
            out.append({"requirement": skill, "kind": kind, "status": status, "note": note})
    years = requirements["years_required"]
    if years:
        months = total_months(evaluation["parsed"]["_detected_sections"].get_section("experience", ""))
        if months is None:
            status, note = "cannot_assess", "No readable employment dates."
        elif months >= years * 12:
            status, note = "supported", f"{months} months of dated experience."
        else:
            status, note = "partially_supported", f"{months} months of dated experience."
        out.append({"requirement": f"{years}+ years of experience", "kind": "required",
                    "status": status, "note": note})
    for sentence in re.split(r"(?<=[.;])\s+|\n", jd_text):
        if re.search(r"\b(?:degree|bachelor|master|b\.?tech|certification|certified|communication|"
                     r"leadership|visa|relocat\w+|clearance)\b", sentence, re.IGNORECASE):
            out.append({"requirement": sentence.strip(" -•*")[:200], "kind": "other",
                        "status": "cannot_assess", "note": "Check this one yourself."})
    return out[:40]


def recommendations(document: ResumeDocument, evaluation: Dict, requirements: List[Dict]) -> List[Dict]:
    items: List[Dict] = []

    def add(title, detail, severity, impact, effort, requirement=None):
        if not any(i["title"] == title for i in items):
            items.append({"title": title, "detail": detail, "severity": severity,
                          "impact": impact, "effort": effort, "related_requirement": requirement})

    # Derived from the scorer's own deductions, so they cannot contradict it.
    for component in evaluation["scores"]["components"]:
        lost = 100 - (component["score"] or 0)
        if component["deductions"]:
            severity = "high" if lost >= 50 else "medium" if lost >= 20 else "low"
            points = round(lost * component["effective_weight"], 1)
            add(f"Improve {component['label']}", " ".join(component["deductions"]), severity,
                f"up to {points} points of this tool's score",
                "low" if component["component"] in ("contact_completeness", "formatting_structure") else "medium")
    for req in requirements:
        if req["status"] in ("missing", "mentioned_without_evidence", "partially_supported"):
            add(f"Job requirement: {req['requirement']}", req["note"],
                "high" if req["kind"] == "required" else "medium", "job match",
                "high" if req["status"] == "missing" else "medium", req["requirement"])
    openings: Dict[str, int] = {}
    for section in document.sections:
        if section.name in ("experience", "projects"):
            for line in section.lines:
                words = re.sub(r"^\W+", "", line).split()
                if words:
                    openings[words[0].lower()] = openings.get(words[0].lower(), 0) + 1
        for line in section.lines:
            if PERSONAL_INFO_RE.match(line):
                add("Remove unnecessary personal information",
                    "Details such as date of birth or marital status are rarely needed.", "medium",
                    "privacy", "low")
    for word, count in openings.items():
        if count >= 3 and word.isalpha():
            add(f"Vary repeated opening '{word.capitalize()}'", f"{count} statements start with it.",
                "low", "readability", "low")
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(items, key=lambda i: order[i["severity"]])


def diff_documents(before: ResumeDocument, after: ResumeDocument) -> Dict[str, List]:
    a = [l for s in before.sections for l in ([s.heading] if s.heading else []) + s.lines]
    b = [l for s in after.sections for l in ([s.heading] if s.heading else []) + s.lines]
    result: Dict[str, List] = {"added": [], "removed": [], "modified": [], "unchanged": []}
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            result["unchanged"] += a[i1:i2]
            continue
        pairs = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        result["modified"] += [{"before": a[i1 + k], "after": b[j1 + k]} for k in range(pairs)]
        result["removed"] += a[i1 + pairs:i2]
        result["added"] += b[j1 + pairs:j2]
    return result


def compare(before: ResumeDocument, after: ResumeDocument, jd_text: Optional[str] = None) -> Dict[str, Any]:
    old, new = evaluate(before.scoring_text(), jd_text), evaluate(after.scoring_text(), jd_text)
    s_old, s_new = old["scores"], new["scores"]
    changes = []

    def explain(group_old, group_new, group):
        for c_old, c_new in zip(group_old, group_new):
            if c_old["score"] != c_new["score"]:
                changes.append({
                    "group": group, "component": c_new["label"],
                    "before": c_old["score"], "after": c_new["score"],
                    "resolved": [d for d in c_old["deductions"] if d not in c_new["deductions"]],
                    "new": [d for d in c_new["deductions"] if d not in c_old["deductions"]]})

    explain(s_old["components"], s_new["components"], "ats")
    job_old, job_new = s_old["job_match"], s_new["job_match"]
    if job_old and job_new:
        explain(job_old["components"], job_new["components"], "job_match")

    def evidenced(e):
        return {v["skill"] for v in e["validation"]["validated_skills"]}

    return {
        "ats_before": s_old["overall_score"], "ats_after": s_new["overall_score"],
        "job_before": job_old["score"] if job_old else None,
        "job_after": job_new["score"] if job_new else None,
        "matched_before": job_old["matched_keywords"] if job_old else [],
        "matched_after": job_new["matched_keywords"] if job_new else [],
        "missing_before": job_old["missing_keywords"] if job_old else [],
        "missing_after": job_new["missing_keywords"] if job_new else [],
        "evidence_gained": sorted(evidenced(new) - evidenced(old)),
        "evidence_lost": sorted(evidenced(old) - evidenced(new)),
        "score_changes": changes,
        "diff": diff_documents(before, after),
        "note": "Scores are this tool's heuristics. A higher score does not mean a better hiring outcome.",
    }
