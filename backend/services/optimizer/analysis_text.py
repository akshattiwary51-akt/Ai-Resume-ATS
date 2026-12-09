"""Text used for ATS analysis, built from a ResumeDocument, including visible custom sections.

Custom sections are classified by their title. Their *content* is placed under a heading the scoring
engine understands (Projects, Certifications or Achievements), so a skill described there is found like
any other. Their *titles*, organisations and date ranges stay out of the analysed text, so a name such as
"Java Club" or a section called "Open Source" is never credited as a skill. Lines already present in a
standard section are not counted a second time."""
import re
from typing import Dict, List, Optional, Tuple

ROLES = ("projects", "research", "publications", "leadership", "awards", "volunteering", "certifications",
         "languages", "coursework", "other_experience", "personal")

# title keyword -> role (first match wins)
_TITLE_ROLES: List[Tuple[str, re.Pattern]] = [
    ("projects", re.compile(r"\b(?:technical\s+projects?|projects?|open[\s-]?source|portfolio|hackathons?|"
                            r"contributions?|side\s+projects?)\b", re.I)),
    ("research", re.compile(r"\b(?:research|thesis|dissertation|lab)\b", re.I)),
    ("publications", re.compile(r"\b(?:publications?|papers?|patents?|talks?|articles?)\b", re.I)),
    ("certifications", re.compile(r"\b(?:certifications?|licen[sc]es?|credentials?|courses? completed|training)\b", re.I)),
    ("awards", re.compile(r"\b(?:awards?|honou?rs?|achievements?|scholarships?|recognition)\b", re.I)),
    ("leadership", re.compile(r"\b(?:leadership|extracurriculars?|extra-?curricular|clubs?|memberships?|societ(?:y|ies))\b", re.I)),
    ("volunteering", re.compile(r"\b(?:volunteer(?:ing)?|community|social work)\b", re.I)),
    ("languages", re.compile(r"\blanguages?\b", re.I)),
    ("coursework", re.compile(r"\b(?:coursework|relevant courses|subjects)\b", re.I)),
    ("personal", re.compile(r"\b(?:interests?|hobbies|references?|declaration|personal)\b", re.I)),
]
# role -> analysis bucket (None = not analysed)
BUCKET = {"projects": "projects", "research": "projects", "publications": "projects",
          "certifications": "certifications", "leadership": "achievements", "awards": "achievements",
          "volunteering": "achievements", "coursework": "achievements", "other_experience": "achievements",
          "languages": None, "personal": None}
HEADING = {"projects": "Projects", "certifications": "Certifications", "achievements": "Achievements"}

_DATE_PAREN = re.compile(r"\s*\((?=[^)]*(?:\d{4}|present|current|ongoing))[^)]*\)\s*$", re.I)
_BULLET = re.compile(r"^\s*[-•*–]\s+")


def classify_custom(title: str) -> str:
    for role, pattern in _TITLE_ROLES:
        if pattern.search(title or ""):
            return role
    return "other_experience"


def _content(line: str, style: str = "") -> Optional[str]:
    """The part of a custom-section line that is evidence: no dates, no organisation name."""
    if _BULLET.match(line):
        return _BULLET.sub("", line).strip() or None
    stripped = _DATE_PAREN.sub("", line).strip()
    if "," in stripped and (style == "records" or stripped != line.strip()):
        stripped = stripped.split(",", 1)[0].strip()      # "Title, Organisation (dates)" -> "Title"
    return stripped or None


def _key(line: str) -> str:
    return re.sub(r"\W+", " ", _BULLET.sub("", line)).strip().casefold()


def build(document) -> Tuple[str, Dict]:
    """Return (analysis_text, report). `document` is a ResumeDocument."""
    standard = [s for s in document.sections if s.name != "custom"]
    seen = {_key(l) for s in standard for l in s.lines}
    extra: Dict[str, List[str]] = {}
    order: List[str] = []
    report = []
    for section in document.sections:
        if section.name != "custom":
            report.append({"section": section.name, "title": section.heading or section.name, "kind": "standard",
                           "status": "included" if section.lines else "empty", "lines": len(section.lines)})
            continue
        role = classify_custom(section.heading)
        bucket = BUCKET[role]
        entry = {"section": "custom", "title": section.heading, "kind": "custom", "role": role}
        lines = [c for c in (_content(l, section.style) for l in section.lines) if c]
        if bucket is None:
            report.append({**entry, "status": "not_analysed", "lines": len(section.lines),
                           "note": "Kept in the resume, but not read as skills or experience."})
            continue
        fresh = []
        for line in lines:
            if _key(line) not in seen:
                seen.add(_key(line))
                fresh.append(line)
        if not fresh:
            report.append({**entry, "status": "empty" if not lines else "duplicate", "lines": 0})
            continue
        extra.setdefault(bucket, [])
        if bucket not in order:
            order.append(bucket)
        extra[bucket] += [f"- {l}" for l in fresh]
        report.append({**entry, "status": "included", "bucket": bucket, "lines": len(fresh)})

    blocks, used = [], set()
    for section in standard:
        lines = list(section.lines)
        if section.name in extra and section.name not in used:
            lines += extra[section.name]
            used.add(section.name)
        body = ([section.heading] if section.heading else []) + lines
        if lines or section.heading:
            blocks.append("\n".join(body))
    for bucket in order:
        if bucket not in used and extra[bucket]:
            blocks.append("\n".join([HEADING[bucket]] + extra[bucket]))
    return "\n\n".join(blocks), {"sections": report}
