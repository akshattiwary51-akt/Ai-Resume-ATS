"""BuilderResume -> ResumeDocument (what exports, scoring and the optimizer use), and back."""
import re
from typing import List, Optional

from backend.services.optimizer.document import ResumeDocument, Section
from backend.services.resume_builder.schema import (
    STANDARD, BuilderResume, Contact, CustomSection, DateValue, Education, Experience, Project, Record,
    Certification, clean, new_id)
from backend.services.scoring_engine import BULLET_RE

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_MONTH_LOOKUP = {m.lower(): i + 1 for i, m in enumerate(MONTHS)}
_MONTH_LOOKUP.update({m.lower(): i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
     "November", "December"])})
_MONTH_LOOKUP["sept"] = 9
CURRENT_WORDS = {"present", "current", "now", "ongoing", "till date", "to date"}


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", clean(text)).strip()


def format_date(value: DateValue) -> str:
    if value.year and value.month and value.day:
        return f"{value.day} {MONTHS[value.month - 1]} {value.year}"
    if value.year and value.month:
        return f"{MONTHS[value.month - 1]} {value.year}"
    if value.year:
        return str(value.year)
    return one_line(value.text or "")


def _range(start: DateValue, end: DateValue, current: bool, expected: Optional[DateValue] = None) -> str:
    left = format_date(start)
    right = "Present" if current else format_date(end)
    if expected is not None and not expected.is_empty() and not current and not right:
        right = f"Expected {format_date(expected)}"
    if left and right:
        return f"{left} - {right}"
    return left or right


def _paren(text: str) -> str:
    return f" ({text})" if text else ""


def _bullets(items: List[str]) -> List[str]:
    return [f"- {t}" for t in (one_line(i) for i in items) if t]


def _join(*parts: str, sep: str = ", ") -> str:
    return sep.join(p for p in (one_line(x) for x in parts) if p)


def _custom_lines(section: CustomSection) -> List[str]:
    if section.type == "text":
        return [one_line(l) for l in section.text.splitlines() if one_line(l)]
    if section.type == "bullets":
        return _bullets(section.items)
    lines: List[str] = []
    for r in section.records:
        head = _join(r.title, r.organization) + _paren(_range(r.start, r.end, r.is_current))
        if not head.strip() and not r.description.strip():
            continue
        lines.append(head.strip())
        for raw in r.description.splitlines():
            text = one_line(re.sub(r"^\s*[-•*]\s*", "", raw))
            if text:
                lines.append(f"- {text}" if re.match(r"^\s*[-•*]\s", raw) else text)
    return lines


def _section_lines(resume: BuilderResume, key: str) -> List[str]:
    if key == "summary":
        return [one_line(l) for l in resume.summary.splitlines() if one_line(l)]
    if key == "skills":
        names = {one_line(s).casefold(): one_line(s) for s in reversed(resume.skills) if one_line(s)}
        return [", ".join(list(names.values())[::-1])] if names else []
    lines: List[str] = []
    if key == "experience":
        for j in resume.experience:
            head = _join(j.title, j.company, j.location) + _paren(_range(j.start, j.end, j.is_current))
            if head.strip():
                lines += [head] + _bullets(j.bullets)
    elif key == "projects":
        for p in resume.projects:
            if one_line(p.name):
                head = _join(p.name, _join(*p.technologies), _join(*p.links, sep=" "), sep=" | ")
                lines += [head] + _bullets(p.bullets)
    elif key == "education":
        for e in resume.education:
            head = _join(e.degree, e.school, e.location) + _paren(_range(e.start, e.end, e.is_current, e.expected))
            if head.strip():
                lines += [head] + _bullets(e.details)
    elif key == "certifications":
        for c in resume.certifications:
            if one_line(c.name):
                issued, expires = format_date(c.issued), format_date(c.expires)
                dates = _join(f"Issued {issued}" if issued else "", f"Expires {expires}" if expires else "")
                lines.append(_join(c.name, c.issuer) + _paren(dates) + (f" | {one_line(c.url)}" if one_line(c.url) else ""))
    return lines


HEADINGS = {"summary": "Summary", "skills": "Skills", "experience": "Experience", "projects": "Projects",
            "education": "Education", "certifications": "Certifications"}


def to_document(resume: BuilderResume) -> ResumeDocument:
    """Visible sections in the user's order. Hidden sections stay in the data, not in the document."""
    c = resume.contact
    contact = _join(c.email, c.phone, c.location, sep=" | ")
    links = _join(*[l for l in c.links if one_line(l)], sep=" | ")
    header = [x for x in [one_line(c.name), contact, links] + [one_line(l) for l in c.extra_lines] if x]
    sections = [Section(name="header", lines=header)] if header else []
    by_id = {s.id: s for s in resume.custom_sections}
    for key in resume.section_order:
        if key in STANDARD:
            if key in resume.hidden_sections:
                continue
            lines = _section_lines(resume, key)
            if lines:
                sections.append(Section(name=key, heading=HEADINGS[key], lines=lines))
        elif key in by_id and by_id[key].visible and one_line(by_id[key].title):
            lines = _custom_lines(by_id[key])
            if lines:
                sections.append(Section(name="custom", heading=one_line(by_id[key].title), lines=lines))
    return ResumeDocument(sections=sections)


# ---------------------------------------------------------------- import of existing resumes

def parse_date_text(text: str) -> DateValue:
    """Best-effort conversion of free text. Anything unclear stays as text; nothing is guessed."""
    raw = one_line(text)
    if not raw:
        return DateValue()
    match = re.fullmatch(r"(?:(\d{1,2})[/-])?(\d{4})", raw) or None
    if match and not match.group(1):
        return DateValue(year=int(match.group(2))) if 1900 <= int(match.group(2)) <= 2100 else DateValue(text=raw)
    if match and 1 <= int(match.group(1)) <= 12 and 1900 <= int(match.group(2)) <= 2100:
        return DateValue(year=int(match.group(2)), month=int(match.group(1)))
    match = re.fullmatch(r"([A-Za-z]{3,9})\.?,?\s+(\d{4})", raw)
    if match and match.group(1).lower() in _MONTH_LOOKUP and 1900 <= int(match.group(2)) <= 2100:
        return DateValue(year=int(match.group(2)), month=_MONTH_LOOKUP[match.group(1).lower()])
    return DateValue(text=raw[:60])


def _split_dates(text: str):
    """'(Jan 2023 - Present)' content -> (start, end, is_current, expected)."""
    expected = DateValue()
    body = one_line(text)
    exp = re.match(r"(?i)^expected\s+(.+)$", body)
    if exp:
        return DateValue(), DateValue(), False, parse_date_text(exp.group(1))
    parts = re.split(r"\s+(?:-|–|—|to)\s+|\s*[–—]\s*", body, maxsplit=1)
    start = parse_date_text(parts[0])
    if len(parts) == 2:
        tail = parts[1].strip()
        if tail.lower() in CURRENT_WORDS:
            return start, DateValue(), True, expected
        exp = re.match(r"(?i)^expected\s+(.+)$", tail)
        if exp:
            return start, DateValue(), False, parse_date_text(exp.group(1))
        return start, parse_date_text(tail), False, expected
    return start, DateValue(), False, expected


_TRAILING = re.compile(r"\s*\(([^()]*)\)\s*$")


def _head_and_dates(line: str):
    match = _TRAILING.search(line)
    if match and re.search(r"\d{4}|present|current|expected", match.group(1), re.IGNORECASE):
        return line[:match.start()].strip(), _split_dates(match.group(1))
    return line.strip(), (DateValue(), DateValue(), False, DateValue())


def _entries(lines: List[str]):
    """Group lines into (head, bullets) pairs; a bullet before any head gets an empty head."""
    groups: List[List] = []
    for line in lines:
        if BULLET_RE.match(line):
            if not groups:
                groups.append(["", []])
            groups[-1][1].append(BULLET_RE.sub("", line).strip())
        else:
            groups.append([line.strip(), []])
    return groups


_URLISH = re.compile(r"^(https?://|www\.)\S+$|^[\w-]+(\.[\w-]+)+(/\S*)?$", re.IGNORECASE)


def _contact_from(lines: List[str]) -> Contact:
    contact = Contact()
    rest = list(lines)
    if rest:
        contact.name = rest.pop(0)
    for line in rest:
        parts = [p.strip() for p in re.split(r"\s*\|\s*", line) if p.strip()]
        if parts and all(_URLISH.match(p) for p in parts) and not any("@" in p for p in parts):
            contact.links += parts
            continue
        leftovers = []
        for part in parts:
            if "@" in part and not contact.email and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", part):
                contact.email = part
            elif re.fullmatch(r"[+\d\s().-]{6,25}", part) and not contact.phone:
                contact.phone = part
            elif not contact.location and len(parts) > 1 and not _URLISH.match(part):
                contact.location = part
            else:
                leftovers.append(part)
        if leftovers:
            contact.extra_lines.append(" | ".join(leftovers))
    return contact


def from_document(document: ResumeDocument) -> BuilderResume:
    """Turn an uploaded or optimized resume into editable data without losing any line.
    Sections that cannot be understood become additional sections with their original text."""
    resume = BuilderResume(section_order=list(STANDARD))
    customs: List[CustomSection] = []
    for section in document.sections:
        lines = [l for l in section.lines if l.strip()]
        if section.name == "header":
            resume.contact = _contact_from(lines)
        elif section.name == "summary" and not resume.summary:
            resume.summary = " ".join(lines)
        elif section.name == "skills" and not resume.skills:
            resume.skills = [s.strip() for l in lines for s in re.split(r"[,;|•]", l) if s.strip()]
        elif section.name == "experience" and not resume.experience:
            for head, bullets in _entries(lines):
                text, (start, end, current, _) = _head_and_dates(head)
                parts = [p.strip() for p in text.split(",")]
                resume.experience.append(Experience(
                    title=parts[0] if parts else "", company=parts[1] if len(parts) > 1 else "",
                    location=", ".join(parts[2:]), start=start, end=end, is_current=current, bullets=bullets))
        elif section.name == "projects" and not resume.projects:
            for head, bullets in _entries(lines):
                parts = [p.strip() for p in head.split("|")]
                links = [p for p in parts[1:] if _URLISH.match(p)]
                tech = [t.strip() for p in parts[1:] if p not in links for t in p.split(",") if t.strip()]
                resume.projects.append(Project(name=parts[0], technologies=tech, links=links, bullets=bullets))
        elif section.name == "education" and not resume.education:
            for head, bullets in _entries(lines):
                text, (start, end, current, expected) = _head_and_dates(head)
                parts = [p.strip() for p in text.split(",")]
                resume.education.append(Education(
                    degree=parts[0] if parts else "", school=parts[1] if len(parts) > 1 else "",
                    location=", ".join(parts[2:]), start=start, end=end, is_current=current,
                    expected=expected, details=bullets))
        elif section.name == "certifications" and not resume.certifications:
            for line in lines:          # every line is kept, bullet or not
                resume.certifications.append(Certification(name=BULLET_RE.sub("", line).strip()))
        else:
            title = section.heading.rstrip(":").strip() or section.name.title()
            is_list = all(BULLET_RE.match(l) for l in lines)
            customs.append(CustomSection(title=title[:80], type="bullets" if is_list else "text",
                                         items=[BULLET_RE.sub("", l).strip() for l in lines] if is_list else [],
                                         text="" if is_list else "\n".join(lines)))
    resume.custom_sections = customs
    resume.section_order = list(STANDARD) + [c.id for c in customs]
    return BuilderResume.model_validate(resume.model_dump())
