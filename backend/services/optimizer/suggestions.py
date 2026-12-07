"""Build reviewable suggestions from a document. Nothing here changes a resume."""
import re
import uuid
from typing import Dict, List, Optional, Tuple

from backend.services.optimizer import llm, rules
from backend.services.optimizer.analysis import PERSONAL_INFO_RE, evaluate
from backend.services.optimizer.document import Operation, ResumeDocument
from backend.services.optimizer.fact_guard import check_facts
from backend.services.scoring_engine import parse_jd_requirements
from backend.services.skill_taxonomy import extract_skills_from_text
from backend.utils.dates import DATE_RANGE_RE, total_months

MODES = ("conservative", "balanced", "keyword")
SUMMARY_STYLES = ("professional", "technical", "concise", "fresher", "experienced", "job_specific")
SENTENCE_SECTIONS = ("summary", "experience", "projects", "achievements")
MAX_SUGGESTIONS = 60
MAX_AI_ITEMS = 12


def jd_terminology(jd_text: str) -> Dict[str, str]:
    """canonical skill -> the wording the job description uses."""
    return {r["name"]: r["matched_as"] for r in extract_skills_from_text(jd_text or "")}


def _is_statement(line: str, section: str) -> bool:
    if section not in SENTENCE_SECTIONS:
        return False
    marker, body = rules.split_bullet(line)
    return bool(marker) or section == "summary" or (len(body.split()) >= 6 and not DATE_RANGE_RE.search(body))


def _suggestion(section, op_type, section_index, line_index, original, proposed, reason, evidence,
                source="rules", requirement=None, questions=None, review_words=None) -> Dict:
    sid = uuid.uuid4().hex[:12]
    return {
        "id": sid, "section": section, "original": original, "proposed": proposed,
        "reason": reason, "evidence": evidence, "related_requirement": requirement,
        "source": source,
        "review_status": "needs_confirmation" if review_words else "ready",
        "unverified_words": review_words or [],
        "questions": questions or [],
        "operation": Operation(op_id=sid, type=op_type, section=section, section_index=section_index,
                               line_index=line_index, original=original, new_text=proposed).model_dump(),
    }


def _requirement_for(text: str, jd_terms: Dict[str, str]) -> Optional[str]:
    hits = [r["name"] for r in extract_skills_from_text(text) if r["name"] in jd_terms]
    return ", ".join(hits) or None


def build_summary(document: ResumeDocument, evaluation: Dict, style: str, jd_text: str,
                  preferences: Dict) -> Tuple[str, List[str], List[str]]:
    """A summary assembled only from verified resume content."""
    parsed, validation = evaluation["parsed"], evaluation["validation"]
    jd = parse_jd_requirements(jd_text) if jd_text else {"required_skills": [], "preferred_skills": []}
    wanted = jd["required_skills"] + jd["preferred_skills"]
    # Only skills with practical evidence are described.
    skills = [v["skill"] for v in validation["validated_skills"]]
    if style == "job_specific" or jd_text:
        skills.sort(key=lambda s: (s not in wanted, s))
    skills = skills[: 3 if style == "concise" else 6 if style == "technical" else 4]

    evidence, notes = [], []
    months = total_months(parsed["_detected_sections"].get_section("experience", ""))
    title = next((e["job_title"] for e in parsed["experience"] if e.get("job_title") and e.get("start_date")), "")
    degree = parsed["education"][0]["degree"] if parsed["education"] else ""
    if style == "experienced" and (months or 0) < 24:
        notes.append("Less than 24 months of dated experience, so no 'experienced' wording is used.")

    if style == "fresher" or not title:
        subject = f"{degree} candidate" if degree else "Candidate"
        if degree:
            evidence.append(f"Education: {degree}")
    else:
        subject = title
        evidence.append(f"Experience heading: {title}")
        if months and months >= 12 and style != "concise":
            years = months // 12
            subject += f" ({years}+ year{'s' if years > 1 else ''} of experience)"
            evidence.append(f"{months} months across the dated roles")

    sentences = []
    if skills:
        sentences.append(f"{subject} with hands-on use of {', '.join(skills)}.")
        evidence += [f"{v['skill']}: {', '.join(v['projects'][:1])}"[:120]
                     for v in validation["validated_skills"] if v["skill"] in skills]
    else:
        sentences.append(f"{subject}.")
        notes.append("No skill has project or experience evidence yet, so none is mentioned.")
    projects = [re.split(r"\s*[|–—:]\s*|\s+-\s+", p["title"])[0] for p in parsed["projects"] if p.get("title")][:2]
    if projects and style != "concise":
        sentences.append(f"Project work includes {' and '.join(projects)}.")
        evidence += [f"Project: {p}" for p in projects]
    certs = parsed.get("certifications", [])
    if certs and style in ("professional", "fresher"):
        sentences.append(f"Certification: {certs[0].rstrip('.')}.")
        evidence.append(f"Certification: {certs[0]}")
    target = (preferences.get("target_role") or "").strip()
    if target and style != "concise":
        sentences.append(f"Seeking a {target} role.")
        evidence.append(f"Your stated target role: {target}")
    return " ".join(sentences), evidence, notes


def generate(document: ResumeDocument, mode: str, jd_text: str = "", preferences: Optional[Dict] = None,
             use_ai: bool = False) -> Dict:
    if mode not in MODES:
        raise ValueError(f"Unknown mode: {mode}")
    preferences = preferences or {}
    jd_terms = jd_terminology(jd_text)
    # Balanced mode spells out the standard name; keyword mode uses the JD's wording.
    terms = jd_terms if mode == "keyword" else {name: name for name in jd_terms if len(name) < 20}
    evaluation = evaluate(document.scoring_text(), jd_text or None)
    suggestions: List[Dict] = []
    statements: List[Tuple[str, int, int, str]] = []
    seen_sections: Dict[str, int] = {}

    for section in document.sections:
        index = seen_sections.get(section.name, 0)
        seen_sections[section.name] = index + 1
        for line_no, line in enumerate(section.lines):
            if PERSONAL_INFO_RE.match(line):
                s = _suggestion(section.name, "remove_line", index, line_no, line, "",
                                "Unnecessary personal information.", [line])
                suggestions.append(s)
                continue
            if section.name == "header":
                continue
            sentence = _is_statement(line, section.name)
            if sentence:
                statements.append((section.name, index, line_no, line))
            proposed, reasons, questions = rules.rewrite(line, mode, terms, sentence=sentence)
            if section.name == "skills" and mode == "keyword" and jd_terms:
                proposed, moved = _reorder_skills(proposed, set(jd_terms))
                reasons += moved
            if proposed != line:
                suggestions.append(_suggestion(
                    section.name, "replace_line", index, line_no, line, proposed, " ".join(reasons),
                    [f"Original line: {line}"], requirement=_requirement_for(proposed, jd_terms),
                    questions=questions))

    notes: List[str] = []
    if mode != "conservative":
        summary = document.find("summary")
        style = preferences.get("summary_style") or ("job_specific" if jd_text else "professional")
        text, evidence, notes = build_summary(document, evaluation, style, jd_text, preferences)
        if evaluation["validation"]["validated_skills"] and (summary is None or summary.lines):
            original = summary.lines[0] if summary else ""
            if summary is None or len(summary.lines) == 1:
                if text != original:
                    # Replacing a summary can drop facts the candidate wrote.
                    lost = check_facts(original, text + " " + " ".join(evidence)) if original else None
                    reason = f"{style.replace('_', ' ').capitalize()} summary built from verified content."
                    if lost and (lost["blocking"] or lost["review"]):
                        reason += " It does not keep everything in your current summary; compare before accepting."
                    suggestions.append(_suggestion(
                        "summary", "replace_line" if summary else "add_summary", 0, 0, original, text,
                        reason, evidence, requirement=_requirement_for(text, jd_terms)))

    ai_status = "not_requested"
    if use_ai:
        ai_status = _apply_ai(suggestions, statements, mode, jd_terms, preferences)

    questions = []
    for name, index, line_no, line in statements:
        _, _, asks = rules.rewrite(line, mode, terms)
        if asks:
            questions.append({"section": name, "section_index": index, "line_index": line_no,
                              "line": line, "question": asks[0]})
    return {"suggestions": suggestions[:MAX_SUGGESTIONS], "questions": questions[:20],
            "notes": notes, "ai_status": ai_status}


def _reorder_skills(line: str, wanted: set) -> Tuple[str, List[str]]:
    """Move job-relevant skills to the front of a comma-separated list."""
    match = re.match(r"^((?:[•\-*]\s*)?(?:[^:,]{1,30}:\s*)?)(.+?)(\.?)$", line)
    if not match or "(" in line:
        return line, []
    items = [i.strip() for i in match.group(2).split(",")]
    if len(items) < 3 or not all(items):
        return line, []
    ordered = sorted(items, key=lambda i: not any(r["name"] in wanted for r in extract_skills_from_text(f"Skills: {i}")))
    if ordered == items:
        return line, []
    return match.group(1) + ", ".join(ordered) + match.group(3), ["Listed skills the job asks for first."]


def _apply_ai(suggestions, statements, mode, jd_terms, preferences) -> str:
    if not llm.is_available():
        return "unavailable"
    facts = (preferences.get("extra_facts") or "")[:1000]
    batch = statements[:MAX_AI_ITEMS]
    items = [{"id": str(i), "text": line, "section": name} for i, (name, _, _, line) in enumerate(batch)]
    try:
        results = llm.rewrite_items(items, _instruction(mode))
    except llm.ProviderError:
        return "failed"
    for i, (name, index, line_no, line) in enumerate(batch):
        result = results.get(str(i))
        if not result or result.text.strip() == line:
            continue
        verdict = check_facts(result.text, f"{line} {facts}")
        if verdict["blocking"] or "\n" in result.text.strip():
            continue                      # discarded: not supported by the source
        suggestion = _suggestion(
            name, "replace_line", index, line_no, line, result.text.strip(),
            result.reason or "AI wording improvement.", [f"Original line: {line}"] + ([f"Your note: {facts}"] if facts else []),
            source="ai", requirement=_requirement_for(result.text, jd_terms),
            review_words=verdict["review"], questions=[result.question] if result.question else [])
        existing = next((k for k, s in enumerate(suggestions)
                         if (s["section"], s["operation"]["section_index"], s["operation"]["line_index"])
                         == (name, index, line_no) and s["operation"]["type"] == "replace_line"), None)
        if existing is None:
            suggestions.append(suggestion)
        else:
            suggestions[existing] = suggestion
    return "used"


def _instruction(mode: str, action: str = "") -> str:
    base = {"conservative": "Fix only grammar and clarity; keep the wording.",
            "balanced": "Improve sentence structure and action verbs.",
            "keyword": "Improve wording; use standard terminology for skills already present."}[mode]
    return f"{base} Requested action: {action.replace('_', ' ')}." if action else base


def regenerate(suggestion: Dict, mode: str, action: str, jd_text: str = "", user_facts: str = "",
               use_ai: bool = False) -> Tuple[Dict, str]:
    """Produce another proposal for one suggestion's original line."""
    if action not in rules.ACTIONS:
        raise ValueError(f"Unknown action: {action}")
    original = suggestion["original"]
    if not original or suggestion["operation"]["type"] != "replace_line":
        raise ValueError("Only rewrites of an existing line can be regenerated; edit this one instead")
    jd_terms = jd_terminology(jd_text)
    sentence = suggestion["section"] in SENTENCE_SECTIONS
    proposed, reasons, questions = rules.rewrite(original, mode, jd_terms, action=action, sentence=sentence)
    source, review, ai_status = "rules", [], "not_requested"
    if use_ai:
        ai_status = "unavailable"
        if llm.is_available():
            try:
                item = {"id": "0", "text": original, "candidate_facts": user_facts[:1000]}
                result = llm.rewrite_items([item], _instruction(mode, action)).get("0")
                ai_status = "used"
                if result:
                    verdict = check_facts(result.text, f"{original} {user_facts}")
                    if verdict["blocking"] or "\n" in result.text.strip():
                        reasons.append("An AI proposal was discarded because it added: "
                                       + "; ".join(verdict["blocking"][:4]) + ".")
                    else:
                        proposed, source, review = result.text.strip(), "ai", verdict["review"]
                        reasons = [result.reason or "AI wording improvement."]
                        questions = [result.question] if result.question else questions
            except llm.ProviderError:
                ai_status = "failed"
    if user_facts and source == "rules":
        questions.append("Without an AI provider your note is not merged automatically; use Edit to include it.")
    updated = dict(suggestion)
    updated.update(proposed=proposed, source=source, unverified_words=review, questions=questions,
                   review_status="needs_confirmation" if review else "ready",
                   reason=" ".join(reasons) or "No safe automatic change was found for this action.")
    updated["operation"] = dict(suggestion["operation"], new_text=proposed)
    return updated, ai_status
