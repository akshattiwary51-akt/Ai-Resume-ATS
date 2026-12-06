"""Dashboard figures computed from stored history entries. Nothing is estimated or filled in."""
from collections import Counter
from typing import Any, Dict, List, Optional


def _job_score(analysis: Dict) -> Optional[float]:
    job = analysis.get("job_match") or {}
    comparison = analysis.get("jd_comparison") or analysis.get("jd_match_analysis") or {}
    value = job.get("score", comparison.get("match_percentage"))
    return None if value is None else float(value)


def summarize(history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Scores from different scoring versions are never mixed: only the newest version is counted."""
    entries = sorted(history, key=lambda e: e.get("created_at") or "")
    if not entries:
        return {"total": 0}
    version_of = lambda e: (e.get("analysis_result") or {}).get("scoring_version")
    current = version_of(entries[-1])
    rows, missing, with_job = [], Counter(), 0
    names: Dict[str, str] = {}
    for entry in entries:
        if version_of(entry) != current:
            continue
        analysis = entry.get("analysis_result") or {}
        job = _job_score(analysis)
        rows.append({"date": entry.get("created_at") or "", "file": entry.get("filename") or "resume",
                     "job_title": entry.get("job_title") or "Resume Analysis",
                     "ats": float(entry.get("ats_score") or 0), "job_match": job})
        if job is None:
            continue
        with_job += 1
        skills = entry.get("missing_keywords") or analysis.get("missing_keywords") or []
        unique: Dict[str, str] = {}
        for skill in (str(s).strip() for s in skills):
            if skill:
                unique.setdefault(skill.casefold(), skill)
        for key, label in unique.items():
            names.setdefault(key, label)
            missing[key] += 1
    scores = [r["ats"] for r in rows]
    return {
        "total": len(entries),
        "excluded_other_versions": len(entries) - len(rows),
        "average": round(sum(scores) / len(scores), 1),
        "highest": max(scores),
        "latest": scores[-1],
        "rows": rows,
        "with_job": with_job,
        "missing": [(names[k], n) for k, n in sorted(missing.items(), key=lambda i: (-i[1], i[0]))[:10]],
    }
