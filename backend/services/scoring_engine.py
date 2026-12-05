"""
Explainable scoring engine — the single implementation of every score.

Deterministic: it reads only the extracted resume text, the detected sections,
the evidence-validation result and the job description text. It never reads LLM
output, so the same inputs give the same score with or without an API key.
(The one time-dependent input is "Present" in employment dates.)
"""
import re
from collections import Counter
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from backend.core.scoring_config import (
    ATSScoringConfig, DEFAULT_SCORING_CONFIG, SCORE_DISCLAIMER, SCORING_VERSION, score_band,
)
from backend.services.section_detector import detect_sections
from backend.services.skill_taxonomy import extract_skills_from_text
from backend.utils.dates import DATE_RANGE_RE, total_months

LABELS = {
    "formatting_structure": "Formatting & Structure",
    "ats_parseability": "ATS Parseability",
    "content_quality": "Content Quality",
    "achievement_quality": "Achievement Quality",
    "skill_evidence": "Skill Evidence",
    "contact_completeness": "Contact & Profile",
    "skill_relevance": "Skill Relevance",
    "keyword_relevance": "Keyword Relevance",
    "experience_relevance": "Experience Relevance",
}

BULLET_RE = re.compile(r"^\s*(?:[•◦▪●\-\*–]|\d+[.)])\s+")

ACTION_VERBS = frozenset("""
achieved administered analyzed analysed architected assisted authored automated built collaborated
completed conducted configured consolidated contributed coordinated created cut debugged decreased
delivered deployed designed developed documented drove enabled engineered established evaluated
executed expanded facilitated generated grew guided handled headed identified implemented improved
increased initiated integrated introduced launched led maintained managed mentored migrated modeled
modelled monitored negotiated operated optimized optimised orchestrated organized organised oversaw
partnered performed pioneered planned prepared presented processed produced programmed published
raised redesigned reduced refactored researched resolved restructured revamped reviewed saved scaled
secured shipped simplified solved spearheaded standardized streamlined supervised supported tested
trained transformed upgraded validated won wrote
""".split())

WEAK_OPENERS = re.compile(r"^(?:responsible for|worked on|helped|involved in|duties included|tasked with)\b", re.I)
PRONOUNS = re.compile(r"\b(?:I|my|me)\b")

QUANTIFIED_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|percent\b|x\b|k\b|m\b|\+)"
    r"|[$₹€£]\s?\d"
    r"|\b\d[\d,.]*\s*(?:users|customers|clients|requests|transactions|records|projects|people|"
    r"members|engineers|developers|students|hours|days|weeks|months|seconds|ms|minutes|services|"
    r"apis|endpoints|tests|bugs|tickets|reports|dashboards|models|rows|files|pages|features|teams|"
    r"lakh|crore|million|billion|gb|tb)\b"
    r"|\b(?:by|from|to|of|over)\s+\d+(?:\.\d+)?\b(?!\s*(?:19|20)\d\d)",
    re.I)

STOPWORDS = frozenset("""
a about above across after all also an and any are as at be because been before being best both
but by can could day do does each etc experience experienced for from good great has have having
help how if in including into is it its job join like looking may must need needed new nice no not
of on one or other our out over own per plus preferred required requirements responsibilities role
should skill skills so strong such team teams than that the their them then there these they this
those through to us using want we well what when where which while who will with within work
working would years year you your ability candidate knowledge understanding familiarity proficiency
proficient excellent bonus ideal seeking hiring company position apply opportunity environment
developer engineer software hands hands-on minimum least degree related field
""".split())

PREFERRED_MARKER = re.compile(r"preferred|nice[\s-]to[\s-]have|bonus|good[\s-]to[\s-]have|desirable|is a plus|a plus\b", re.I)
REQUIRED_MARKER = re.compile(r"required|requirements|must[\s-]have|you must|mandatory|qualifications|responsibilities", re.I)


def _component(name: str, score: Optional[float], evidence=None, deductions=None,
               suggestions=None, status: str = "available") -> Dict[str, Any]:
    return {
        "component": name,
        "label": LABELS[name],
        "score": None if score is None else round(max(0.0, min(100.0, score)), 1),
        "max_score": 100,
        "status": status,
        "evidence": evidence or [],
        "deductions": deductions or [],
        "suggestions": suggestions or [],
    }


def _unavailable(name: str, reason: str) -> Dict[str, Any]:
    return _component(name, None, deductions=[], suggestions=[], evidence=[reason], status="unavailable")


# ── Resume statements ──────────────────────────────────────────

def join_wrapped_lines(section: str) -> List[str]:
    """Re-join statements that text extraction wrapped onto a second line."""
    lines: List[str] = []
    for line in section.split("\n"):
        stripped = line.strip()
        previous = lines[-1].strip() if lines else ""
        # Only a bullet or a sentence-length line can have wrapped; a name or a
        # short heading followed by a lowercase line (an e-mail address) has not.
        if stripped and stripped[0].islower() and previous and (
                BULLET_RE.match(previous) or len(previous.split()) >= 6):
            lines[-1] = f"{lines[-1].rstrip()} {stripped}"
        else:
            lines.append(line)
    return lines

def _statements(sections: Dict[str, str]) -> List[Tuple[str, bool]]:
    """Descriptive lines from experience/projects/achievements as (text, had_bullet)."""
    out: List[Tuple[str, bool]] = []
    for name in ("experience", "projects", "achievements"):
        for line in join_wrapped_lines(sections.get(name, "")):
            marked = bool(BULLET_RE.match(line))
            body = BULLET_RE.sub("", line).strip()
            if not body or DATE_RANGE_RE.search(body):
                continue
            first = body.split()[0].lower().strip(".,:")
            if marked or (len(body.split()) >= 6) or first in ACTION_VERBS:
                out.append((body, marked))
    return out


def _quote(text: str) -> str:
    return f"\u201c{text[:90]}{'…' if len(text) > 90 else ''}\u201d"


# ── General components ─────────────────────────────────────────

def _formatting_structure(sections: Dict[str, str], statements, cfg) -> Dict:
    checks = [
        ("experience", 25, "Experience"), ("education", 20, "Education"),
        ("skills", 20, "Skills"), ("summary", 10, "Summary"), ("projects", 10, "Projects"),
    ]
    score, evidence, deductions, suggestions = 0.0, [], [], []
    for key, points, label in checks:
        if sections.get(key, "").strip():
            score += points
            evidence.append(f"{label} section detected")
        else:
            deductions.append(f"-{points}: no {label} section detected")
            suggestions.append(f"Add a clearly headed {label} section if you have content for it.")
    bullets = sum(1 for _, marked in statements if marked)
    if bullets >= cfg.thresholds.min_bullets:
        score += 15
        evidence.append(f"{bullets} bulleted statements")
    else:
        deductions.append(f"-15: fewer than {cfg.thresholds.min_bullets} bulleted statements in experience/projects")
        suggestions.append("Describe experience and projects as short bullet points.")
    return _component("formatting_structure", score, evidence, deductions, suggestions)


def _ats_parseability(text: str, cfg) -> Dict:
    t = cfg.thresholds
    words = len(text.split())
    score, evidence, deductions, suggestions = 100.0, [f"{words} words of selectable text"], [], []
    if words < t.min_words:
        lost = round((t.min_words - words) / t.min_words * 100, 1)
        score -= lost
        deductions.append(f"-{lost}: only {words} words extracted (expected at least {t.min_words})")
        suggestions.append("Check that your resume text is selectable and complete.")
    table_chars = len(re.findall(r"[│┤├┼┴┬╔╗╚╝═║╠╣╦╩]", text))
    if table_chars > t.table_char_limit:
        score -= t.table_char_deduction
        deductions.append(f"-{t.table_char_deduction:g}: {table_chars} table/box-drawing characters")
        suggestions.append("Replace tables and drawn boxes with plain headings and lists.")
    garbled = text.count("\ufffd") + len(re.findall(r"\(cid:\d+\)", text))
    if garbled:
        score -= t.garbled_deduction
        deductions.append(f"-{t.garbled_deduction:g}: {garbled} unreadable characters in extracted text")
        suggestions.append("Re-export the file with a standard font.")
    return _component("ats_parseability", score, evidence, deductions, suggestions)


def _content_quality(statements, cfg) -> Dict:
    t = cfg.thresholds
    if not statements:
        return _component("content_quality", 0,
                          deductions=["-100: no descriptive statements under experience or projects"],
                          suggestions=["Add bullet points describing what you did."])
    n = len(statements)
    verbs = [s for s, _ in statements if s.split()[0].lower().strip(".,:") in ACTION_VERBS]
    weak = [s for s, _ in statements if WEAK_OPENERS.match(s) or PRONOUNS.search(s)]
    odd_length = [s for s, _ in statements
                  if not t.bullet_min_words <= len(s.split()) <= t.bullet_max_words]
    parts = [
        (t.action_verb_points, n - len(verbs), "do not start with an action verb",
         "Start each statement with the action you took."),
        (t.plain_voice_points, len(weak), "use weak openers or first-person pronouns",
         "Replace 'Responsible for' / 'I' phrasing with a direct verb."),
        (t.length_points, len(odd_length),
         f"are shorter than {t.bullet_min_words} or longer than {t.bullet_max_words} words",
         "Keep statements to one or two lines."),
    ]
    score, deductions, suggestions = 100.0, [], []
    for points, failing, reason, tip in parts:
        if failing:
            lost = round(points * failing / n, 1)
            score -= lost
            deductions.append(f"-{lost}: {failing} of {n} statements {reason}")
            suggestions.append(tip)
    evidence = [f"{len(verbs)} of {n} statements start with an action verb"]
    return _component("content_quality", score, evidence, deductions, suggestions)


def _achievement_quality(statements, cfg) -> Dict:
    if not statements:
        return _component("achievement_quality", 0,
                          deductions=["-100: no statements that could show achievements"],
                          suggestions=["Add statements describing outcomes of your work."])
    n = len(statements)
    quantified = [s for s, _ in statements if QUANTIFIED_RE.search(s)]
    share = len(quantified) / n
    target = cfg.thresholds.quantified_target_share
    score = min(1.0, share / target) * 100
    deductions, suggestions = [], []
    if score < 100:
        deductions.append(f"-{round(100 - score, 1)}: {len(quantified)} of {n} statements include a measurable "
                          f"result (full marks at {target:.0%})")
        suggestions.append("Where you know the real figure, add it (scale, time saved, volume). Do not estimate "
                           "numbers you cannot defend.")
    evidence = [_quote(s) for s in quantified[:3]]
    return _component("achievement_quality", score, evidence, deductions, suggestions)


def _skill_evidence(validation: Dict) -> Dict:
    validated = validation.get("validated_skills", [])
    unvalidated = validation.get("unvalidated_skills", [])
    total = len(validated) + len(unvalidated)
    if total:
        share = len(validated) / total
    else:
        share = float(validation.get("validation_percentage", 0.0))
    if not total and not share:
        return _component("skill_evidence", 0, deductions=["-100: no recognised skills found"],
                          suggestions=["Add a Skills section listing tools you have actually used."])
    score = share * 100
    evidence = [f"{v['skill']} supported by: {', '.join(v.get('projects', [])[:1]) or 'resume text'}"[:140]
                for v in validated[:5]]
    deductions, suggestions = [], []
    if score < 100:
        names = ", ".join(unvalidated[:6]) or "some skills"
        deductions.append(f"-{round(100 - score, 1)}: listed without experience/project/certification evidence: {names}")
        suggestions.append("Mention where you used each skill, or remove skills you cannot support.")
    return _component("skill_evidence", score, evidence, deductions, suggestions)


def _contact_completeness(text: str, header: str) -> Dict:
    head = header or text[:600]
    checks = [
        ("Email address", 40, re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)),
        ("Phone number", 30, re.search(r"(?<!\d)(?:\+?\d[\s\-().]*){10,13}(?!\d)", head)),
        ("LinkedIn profile", 15, re.search(r"linkedin\.com/in/|\blinkedin\b", text, re.I)),
        ("GitHub or portfolio link", 15, re.search(r"github\.com/|\bgithub\b|\bportfolio\b", text, re.I)),
    ]
    score, evidence, deductions, suggestions = 0.0, [], [], []
    for label, points, found in checks:
        if found:
            score += points
            evidence.append(f"{label} present")
        else:
            deductions.append(f"-{points}: {label.lower() if label[0] != 'L' and label[0] != 'G' else label} not found")
            suggestions.append(f"Add your {label[0].lower() + label[1:] if label[0] not in 'LG' else label} if you have one.")
    return _component("contact_completeness", score, evidence, deductions, suggestions)


# ── Job description ────────────────────────────────────────────

def parse_jd_requirements(jd_text: str, cfg: ATSScoringConfig = DEFAULT_SCORING_CONFIG) -> Dict[str, Any]:
    """Split a JD into required skills, preferred skills, other terms and years."""
    required_lines, preferred_lines = [], []
    heading_mode = "required"
    for line in jd_text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        is_heading = len(stripped.split()) <= 6 and (
            stripped.endswith(":") or PREFERRED_MARKER.search(stripped) or REQUIRED_MARKER.search(stripped)
        ) and not extract_skills_from_text(stripped)
        if is_heading:
            heading_mode = "preferred" if PREFERRED_MARKER.search(stripped) else "required"
            continue
        for sentence in re.split(r"(?<=[.;!?])\s+", stripped):
            if PREFERRED_MARKER.search(sentence):
                preferred_lines.append(sentence)
            elif REQUIRED_MARKER.search(sentence):
                required_lines.append(sentence)
            else:
                (preferred_lines if heading_mode == "preferred" else required_lines).append(sentence)

    def skills(lines):
        return {r["name"] for r in extract_skills_from_text("\n".join(lines))}

    required = skills(required_lines)
    preferred = skills(preferred_lines) - required

    skill_words = set()
    for record in extract_skills_from_text(jd_text):
        skill_words.update(re.findall(r"[a-z0-9+#]+", f"{record['name']} {record['matched_as']}".lower()))
    words = [w.strip(".-") for w in re.findall(r"[a-z][a-z0-9+#.\-]{2,}", jd_text.lower())]
    counts = Counter(w for w in words
                     if len(w) > 2 and w not in STOPWORDS and w not in skill_words
                     and not extract_skills_from_text(w))
    keywords = [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    years = [int(m) for m in re.findall(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?years?\b[^.\n]{0,60}?experience",
                                        jd_text, re.I)]
    years += [int(m) for m in re.findall(r"experience[^.\n\d]{0,30}?(\d{1,2})\s*\+?\s*years?\b", jd_text, re.I)]
    return {
        "required_skills": sorted(required),
        "preferred_skills": sorted(preferred),
        "keywords": keywords[: cfg.thresholds.max_jd_keywords],
        "years_required": min(years) if years else None,
    }


def _skill_relevance(requirements: Dict, resume_skills: set, cfg) -> Tuple[Dict, List[str], List[str]]:
    required, preferred = requirements["required_skills"], requirements["preferred_skills"]
    if not required and not preferred:
        return _unavailable("skill_relevance", "No recognised skills found in the job description"), [], []
    pw = cfg.thresholds.preferred_skill_weight
    weighted = [(s, 1.0, "required") for s in required] + [(s, pw, "preferred") for s in preferred]
    total = sum(w for _, w, _ in weighted)
    matched = [s for s, _, _ in weighted if s in resume_skills]
    missing = [(s, w, kind) for s, w, kind in weighted if s not in resume_skills]
    score = sum(w for s, w, _ in weighted if s in resume_skills) / total * 100
    deductions = [f"-{round(w / total * 100, 1)}: {kind} skill {s} not found in the resume" for s, w, kind in missing]
    suggestions = [f"If you have real experience with {s}, show where you used it." for s, _, _ in missing[:5]]
    evidence = [f"{s} found in the resume" for s in matched]
    return (_component("skill_relevance", score, evidence, deductions, suggestions),
            matched, [s for s, _, _ in missing])


def _keyword_relevance(requirements: Dict, text: str) -> Tuple[Dict, List[str], List[str]]:
    keywords = requirements["keywords"]
    if not keywords:
        return _unavailable("keyword_relevance", "No distinctive non-skill terms in the job description"), [], []
    lower = text.lower()

    def present(word):
        stem = word[:-1] if word.endswith("s") and len(word) > 4 else word
        return re.search(rf"(?<![a-z0-9]){re.escape(stem)}(?:s|es|ing|ed)?(?![a-z0-9])", lower) is not None

    matched = [k for k in keywords if present(k)]
    missing = [k for k in keywords if k not in matched]
    score = len(matched) / len(keywords) * 100
    deductions = ([f"-{round(100 - score, 1)}: job description terms not found: {', '.join(missing[:8])}"]
                  if missing else [])
    suggestions = (["Use the job description's wording where it truthfully describes your work."]
                   if missing else [])
    evidence = [f"Terms found: {', '.join(matched[:8])}"] if matched else []
    return _component("keyword_relevance", score, evidence, deductions, suggestions), matched, missing


def _experience_relevance(requirements: Dict, sections: Dict, today: Optional[date]) -> Dict:
    needed = requirements["years_required"]
    if not needed:
        return _unavailable("experience_relevance", "The job description states no years of experience")
    months = total_months(sections.get("experience", ""), today)
    if months is None:
        return _unavailable("experience_relevance", "No date ranges could be read in the Experience section")
    score = min(1.0, months / (needed * 12)) * 100
    evidence = [f"{months} months of dated experience; the job asks for {needed} year(s)"]
    deductions = [] if score >= 100 else [f"-{round(100 - score, 1)}: dated experience is below {needed} year(s)"]
    return _component("experience_relevance", score, evidence, deductions, [])


# ── Aggregation (the only formula) ─────────────────────────────

def _aggregate(components: List[Dict], weights: Dict[str, float]) -> Tuple[Optional[float], float]:
    """Weighted mean over available components; returns (score, weight coverage)."""
    coverage = sum(weights[c["component"]] for c in components if c["status"] == "available")
    total = 0.0
    for c in components:
        weight = weights[c["component"]]
        effective = weight / coverage if c["status"] == "available" and coverage else 0.0
        contribution = (c["score"] or 0.0) * effective
        c["weight"] = round(weight, 4)
        c["effective_weight"] = round(effective, 4)
        c["contribution"] = round(contribution, 2)
        total += contribution
    return (round(total, 1) if coverage else None), round(coverage, 4)


def score_resume(
    text: str,
    skill_validation: Dict,
    jd_text: Optional[str] = None,
    detected_sections: Optional[object] = None,
    config: ATSScoringConfig = DEFAULT_SCORING_CONFIG,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    detected = detected_sections or detect_sections(text)
    sections = detected.sections
    statements = _statements(sections)

    general = [
        _formatting_structure(sections, statements, config),
        _ats_parseability(text, config),
        _content_quality(statements, config),
        _achievement_quality(statements, config),
        _skill_evidence(skill_validation),
        _contact_completeness(text, detected.header),
    ]
    # A document with no text has nothing to assess.
    if not text.strip():
        for c in general:
            c.update(score=0.0, evidence=[], deductions=["-100: no text to assess"])
    overall, coverage = _aggregate(general, config.general_weights)
    band, description = score_band(overall or 0.0)

    result = {
        "scoring_version": SCORING_VERSION,
        "overall_score": overall or 0.0,
        "score_band": band,
        "interpretation": description,
        "disclaimer": SCORE_DISCLAIMER,
        "weight_coverage": coverage,
        "components": general,
        "job_match": None,
        "not_assessed": ["Grammar and spelling are not checked."],
    }

    if jd_text and jd_text.strip():
        requirements = parse_jd_requirements(jd_text, config)
        resume_skills = {r["name"] for r in extract_skills_from_text(text)}
        skill_c, matched_skills, missing_skills = _skill_relevance(requirements, resume_skills, config)
        keyword_c, matched_terms, missing_terms = _keyword_relevance(requirements, text)
        experience_c = _experience_relevance(requirements, sections, today)
        job_components = [skill_c, keyword_c, experience_c]
        job_score, job_coverage = _aggregate(job_components, config.job_match_weights)
        reason = None
        if skill_c["status"] == "unavailable":
            # Word overlap alone is too weak to call a job match.
            job_score, reason = None, "No recognised skills in the job description, so no match score is given."
        job_band = score_band(job_score)[0] if job_score is not None else None
        result["job_match"] = {
            "score": job_score,
            "score_band": job_band,
            "unavailable_reason": reason,
            "weight_coverage": job_coverage,
            "components": job_components,
            "requirements": requirements,
            "matched_skills": matched_skills,
            "missing_skills": missing_skills,
            "matched_keywords": matched_skills + matched_terms,
            "missing_keywords": missing_skills + missing_terms,
        }
    return result
