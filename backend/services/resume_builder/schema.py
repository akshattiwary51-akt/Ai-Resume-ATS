"""Structured resume model. Entries and sections have stable IDs (never list positions).

Validation is in two levels. Drafts accept incomplete work: the structure, types and size
limits are enforced (ValueError -> 422) and problems are reported as `issues`. Finalizing a
version additionally requires that no issue has severity "error".
"""
import calendar
import json
import os
import re
import uuid
from datetime import date
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.services.section_detector import classify_line

STANDARD = ["summary", "skills", "experience", "projects", "education", "certifications"]
SCHEMA_VERSION = 2
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^[+\d\s().-]{6,25}$")
_URL = re.compile(r"^(https?://)?([\w-]+\.)+[a-z]{2,}(:\d+)?(/\S*)?$", re.IGNORECASE)
RESERVED_MATCHES = {"summary", "skills", "experience", "education", "certifications"}


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def limits() -> Dict[str, int]:
    """Backend safety limits. Configurable by environment variable; none are enforced in the UI."""
    def number(name, default):
        try:
            return max(1, int(os.getenv(name, default)))
        except ValueError:
            return default
    return {"payload_bytes": number("BUILDER_MAX_PAYLOAD_BYTES", 400_000),
            "entries": number("BUILDER_MAX_ENTRIES", 100),
            "bullets": number("BUILDER_MAX_BULLETS", 60),
            "line_chars": number("BUILDER_MAX_LINE_CHARS", 600),
            "text_chars": number("BUILDER_MAX_TEXT_CHARS", 5000),
            "custom_sections": number("BUILDER_MAX_CUSTOM_SECTIONS", 30),
            "skills": number("BUILDER_MAX_SKILLS", 200)}


def clean(text: str) -> str:
    return _CONTROL.sub("", text or "")


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=False)


class DateValue(_Model):
    """A date that keeps its precision. `text` holds legacy free text that could not be parsed."""
    year: Optional[int] = Field(None, ge=1900, le=2100)
    month: Optional[int] = Field(None, ge=1, le=12)
    day: Optional[int] = Field(None, ge=1, le=31)
    text: Optional[str] = Field(None, max_length=60)

    @property
    def precision(self) -> str:
        if self.year and self.month and self.day:
            return "day"
        if self.year and self.month:
            return "month"
        return "year" if self.year else ("text" if self.text else "unknown")

    def is_empty(self) -> bool:
        return not (self.year or self.month or self.day or (self.text or "").strip())

    def bounds(self):
        """Earliest and latest instant this date can mean, or None for unusable dates."""
        if not self.year or (self.day and not self.month):
            return None
        low = (self.year, self.month or 1, self.day or 1)
        if self.day:
            return low, low
        month = self.month or 12
        return low, (self.year, month, calendar.monthrange(self.year, month)[1])


class Experience(_Model):
    id: str = Field(default_factory=new_id)
    title: str = ""
    company: str = ""
    location: str = ""
    start: DateValue = Field(default_factory=DateValue)
    end: DateValue = Field(default_factory=DateValue)
    is_current: bool = False
    bullets: List[str] = []


class Project(_Model):
    id: str = Field(default_factory=new_id)
    name: str = ""
    technologies: List[str] = []
    links: List[str] = []
    bullets: List[str] = []


class Education(_Model):
    id: str = Field(default_factory=new_id)
    degree: str = ""
    school: str = ""
    location: str = ""
    start: DateValue = Field(default_factory=DateValue)
    end: DateValue = Field(default_factory=DateValue)
    is_current: bool = False
    expected: DateValue = Field(default_factory=DateValue)     # expected graduation
    details: List[str] = []


class Certification(_Model):
    id: str = Field(default_factory=new_id)
    name: str = ""
    issuer: str = ""
    issued: DateValue = Field(default_factory=DateValue)
    expires: DateValue = Field(default_factory=DateValue)
    url: str = ""


class Record(_Model):
    id: str = Field(default_factory=new_id)
    title: str = ""
    organization: str = ""
    start: DateValue = Field(default_factory=DateValue)
    end: DateValue = Field(default_factory=DateValue)
    is_current: bool = False
    description: str = ""


class CustomSection(_Model):
    id: str = Field(default_factory=new_id)
    title: str = ""
    type: Literal["text", "bullets", "records"] = "bullets"
    text: str = ""
    items: List[str] = []
    records: List[Record] = []
    visible: bool = True


class Contact(_Model):
    name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    links: List[str] = []
    extra_lines: List[str] = []       # lines of an imported resume that could not be classified


class BuilderResume(_Model):
    schema_version: int = SCHEMA_VERSION
    contact: Contact = Field(default_factory=Contact)
    summary: str = ""
    skills: List[str] = []
    experience: List[Experience] = []
    projects: List[Project] = []
    education: List[Education] = []
    certifications: List[Certification] = []
    custom_sections: List[CustomSection] = []
    section_order: List[str] = Field(default_factory=lambda: list(STANDARD))
    hidden_sections: List[str] = []

    @field_validator("*", mode="before")
    @classmethod
    def _no_control_chars(cls, value):
        return clean(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def _structure(self):
        ids = [x.id for group in (self.experience, self.projects, self.education, self.certifications,
                                  self.custom_sections) for x in group]
        ids += [r.id for s in self.custom_sections for r in s.records]
        if any(not _ID.match(i) for i in ids):
            raise ValueError("An entry has an invalid id")
        if len(ids) != len(set(ids)) or {s.id for s in self.custom_sections} & set(STANDARD):
            raise ValueError("Entry and section ids must be unique")
        valid = STANDARD + [s.id for s in self.custom_sections]
        order = [i for i in dict.fromkeys(self.section_order) if i in valid]
        self.section_order = order + [i for i in valid if i not in order]   # never lose a section
        self.hidden_sections = [i for i in dict.fromkeys(self.hidden_sections) if i in STANDARD]
        return self


def enforce_limits(resume: BuilderResume, raw_bytes: Optional[int] = None) -> None:
    """Raise ValueError if the resume is larger than the configured safety limits."""
    cap = limits()
    size = raw_bytes if raw_bytes is not None else len(resume.model_dump_json().encode())
    if size > cap["payload_bytes"]:
        raise ValueError(f"The resume is larger than the allowed {cap['payload_bytes'] // 1000} KB")
    counts = {"experience": resume.experience, "projects": resume.projects, "education": resume.education,
              "certifications": resume.certifications}
    for name, group in counts.items():
        if len(group) > cap["entries"]:
            raise ValueError(f"Too many {name} entries (maximum {cap['entries']})")
    if len(resume.custom_sections) > cap["custom_sections"]:
        raise ValueError(f"Too many custom sections (maximum {cap['custom_sections']})")
    if len(resume.skills) > cap["skills"]:
        raise ValueError(f"Too many skills (maximum {cap['skills']})")
    if len(resume.summary) > cap["text_chars"]:
        raise ValueError(f"The summary is longer than {cap['text_chars']} characters")
    bullet_lists = ([e.bullets for e in resume.experience] + [p.bullets for p in resume.projects]
                    + [e.details for e in resume.education] + [s.items for s in resume.custom_sections])
    for bullets in bullet_lists:
        if len(bullets) > cap["bullets"]:
            raise ValueError(f"Too many bullets in one entry (maximum {cap['bullets']})")
        if any(len(b) > cap["line_chars"] for b in bullets):
            raise ValueError(f"A bullet is longer than {cap['line_chars']} characters")
    for section in resume.custom_sections:
        if len(section.text) > cap["text_chars"] or any(len(r.description) > cap["text_chars"] for r in section.records):
            raise ValueError(f"Text in '{section.title or 'a custom section'}' is longer than {cap['text_chars']} characters")
        if len(section.records) > cap["entries"] or len(section.items) > cap["entries"]:
            raise ValueError(f"Too many entries in '{section.title or 'a custom section'}'")


def parse_resume(data: Dict, raw_bytes: Optional[int] = None) -> BuilderResume:
    """Validate untrusted input. Raises ValueError with a readable message."""
    from pydantic import ValidationError
    try:
        resume = BuilderResume.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"] if not isinstance(p, int))
        raise ValueError(f"{where}: {first['msg']}" if where else first["msg"]) from exc
    enforce_limits(resume, raw_bytes if raw_bytes is not None else len(json.dumps(data, default=str).encode()))
    return resume


# ---------------------------------------------------------------- issues

def _date_issues(label: str, value: DateValue, path: str) -> List[Dict]:
    found = []
    if value.month and not value.year:
        found.append(_issue(path, f"{label}: choose a year as well as the month.", "error"))
    elif value.day and not value.month:
        found.append(_issue(path, f"{label}: choose a month as well as the day.", "error"))
    elif value.year and value.month and value.day and value.day > calendar.monthrange(value.year, value.month)[1]:
        found.append(_issue(path, f"{label}: that day does not exist in the chosen month.", "error"))
    return found


def _issue(path: str, message: str, severity: str = "error") -> Dict:
    return {"path": path, "message": message, "severity": severity}


def _range_issues(label: str, start: DateValue, end: DateValue, current: bool, path: str) -> List[Dict]:
    found = _date_issues(f"{label} start date", start, path) + (
        [] if current else _date_issues(f"{label} end date", end, path))
    if not current and not found:
        low, high = start.bounds(), end.bounds()
        if low and high and high[1] < low[0]:
            found.append(_issue(path, f"{label}: the end date is before the start date.", "error"))
    return found


def issues(resume: BuilderResume) -> List[Dict]:
    """Everything a reader would want fixed. Errors block finalizing; warnings do not."""
    found: List[Dict] = []
    contact = resume.contact
    if not contact.name.strip():
        found.append(_issue("contact.name", "Enter your name."))
    if contact.email.strip() and not _EMAIL.match(contact.email.strip()):
        found.append(_issue("contact.email", "The email address does not look valid."))
    if contact.phone.strip() and not (_PHONE.match(contact.phone.strip()) and len(re.sub(r"\D", "", contact.phone)) >= 6):
        found.append(_issue("contact.phone", "The phone number does not look valid."))
    for link in contact.links:
        if link.strip() and not _URL.match(link.strip()):
            found.append(_issue("contact.links", f"'{link.strip()[:60]}' does not look like a web address."))
    for job in resume.experience:
        label = job.title.strip() or job.company.strip() or "An experience entry"
        found += _range_issues(label, job.start, job.end, job.is_current, f"experience.{job.id}")
        if not (job.title.strip() or job.company.strip()):
            found.append(_issue(f"experience.{job.id}", "An experience entry has no title or company and will be left out.", "warning"))
    for school in resume.education:
        label = school.degree.strip() or school.school.strip() or "An education entry"
        found += _range_issues(label, school.start, school.end, school.is_current, f"education.{school.id}")
        found += _date_issues(f"{label} expected graduation", school.expected, f"education.{school.id}")
        low, high = school.start.bounds(), school.expected.bounds()
        if low and high and high[1] < low[0]:
            found.append(_issue(f"education.{school.id}", f"{label}: the expected graduation is before the start date."))
    for cert in resume.certifications:
        label = cert.name.strip() or "A certification"
        found += _range_issues(label, cert.issued, cert.expires, False, f"certifications.{cert.id}")
        if cert.url.strip() and not _URL.match(cert.url.strip()):
            found.append(_issue(f"certifications.{cert.id}", f"{label}: the credential link does not look valid."))
    for project in resume.projects:
        for link in project.links:
            if link.strip() and not _URL.match(link.strip()):
                found.append(_issue(f"projects.{project.id}", f"'{link.strip()[:60]}' does not look like a web address."))
    titles = []
    for section in resume.custom_sections:
        title = section.title.strip()
        path = f"custom_sections.{section.id}"
        if not title:
            found.append(_issue(path, "Give every additional section a title."))
            continue
        match = classify_line(title)[0]
        if (match and match[0] in RESERVED_MATCHES) or title.casefold() in ("projects", "project", "header"):
            found.append(_issue(path, f"'{title}' is a standard section. Use the built-in {title.lower()} section instead."))
        if title.casefold() in titles:
            found.append(_issue(path, f"There are two sections called '{title}'.", "warning"))
        titles.append(title.casefold())
        for record in section.records:
            found += _range_issues(record.title.strip() or title, record.start, record.end, record.is_current, path)
    if not (resume.experience or resume.projects or resume.education or resume.skills or resume.custom_sections
            or resume.summary.strip()):
        found.append(_issue("resume", "Add at least one section with content."))
    return found


def blocking(found: List[Dict]) -> List[Dict]:
    return [i for i in found if i["severity"] == "error"]
