"""Turn the resume builder form into a ResumeDocument. Only what the user typed is used:
nothing is generated, filled in or inferred."""
import re
from typing import List, Optional

from pydantic import BaseModel, Field

from backend.services.optimizer.document import MAX_LINE_CHARS, ResumeDocument, Section

BULLET = "- "
_URL = re.compile(r"^(https?://)?[\w.-]+\.[a-z]{2,}(/\S*)?$", re.IGNORECASE)


def _one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()[:MAX_LINE_CHARS]


class ExperienceEntry(BaseModel):
    title: str = Field("", max_length=120)
    company: str = Field("", max_length=120)
    start: str = Field("", max_length=30)
    end: str = Field("", max_length=30)
    bullets: List[str] = Field(default_factory=list, max_length=12)


class ProjectEntry(BaseModel):
    name: str = Field("", max_length=120)
    tools: str = Field("", max_length=200)
    bullets: List[str] = Field(default_factory=list, max_length=8)


class EducationEntry(BaseModel):
    degree: str = Field("", max_length=160)
    school: str = Field("", max_length=160)
    start: str = Field("", max_length=30)
    end: str = Field("", max_length=30)


class BuilderInput(BaseModel):
    name: str = Field(..., max_length=80)
    email: str = Field("", max_length=120)
    phone: str = Field("", max_length=40)
    location: str = Field("", max_length=80)
    links: List[str] = Field(default_factory=list, max_length=4)
    summary: str = Field("", max_length=600)
    skills: List[str] = Field(default_factory=list, max_length=40)
    experience: List[ExperienceEntry] = Field(default_factory=list, max_length=8)
    projects: List[ProjectEntry] = Field(default_factory=list, max_length=8)
    education: List[EducationEntry] = Field(default_factory=list, max_length=6)
    certifications: List[str] = Field(default_factory=list, max_length=10)


def _dates(start: str, end: str) -> str:
    start, end = _one_line(start), _one_line(end)
    if start and end:
        return f" ({start} - {end})"
    return f" ({start or end})" if start or end else ""


def _bullets(items: List[str]) -> List[str]:
    return [BULLET + line for line in (_one_line(i) for i in items) if line]


def problems(data: BuilderInput) -> List[str]:
    found = []
    if not _one_line(data.name):
        found.append("Enter your name.")
    if data.email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", data.email.strip()):
        found.append("The email address does not look valid.")
    found += [f"'{link}' does not look like a link." for link in data.links if link.strip() and not _URL.match(link.strip())]
    if not (data.experience or data.projects or data.education or data.skills):
        found.append("Add at least one section: experience, projects, education or skills.")
    return found


def build(data: BuilderInput) -> ResumeDocument:
    sections: List[Section] = []
    contact = " | ".join(x for x in (_one_line(data.email), _one_line(data.phone), _one_line(data.location)) if x)
    header = [_one_line(data.name)] + ([contact] if contact else []) + \
             [" | ".join(_one_line(l) for l in data.links if l.strip())] * bool(any(l.strip() for l in data.links))
    sections.append(Section(name="header", lines=header))
    if _one_line(data.summary):
        sections.append(Section(name="summary", heading="Summary", lines=[_one_line(data.summary)]))
    skills = list({_one_line(s).casefold(): _one_line(s) for s in reversed(data.skills) if _one_line(s)}.values())[::-1]
    if skills:
        sections.append(Section(name="skills", heading="Skills", lines=[", ".join(skills)]))
    lines: List[str] = []
    for job in data.experience:
        title = ", ".join(x for x in (_one_line(job.title), _one_line(job.company)) if x)
        if title:
            lines += [title + _dates(job.start, job.end)] + _bullets(job.bullets)
    if lines:
        sections.append(Section(name="experience", heading="Experience", lines=lines))
    lines = []
    for project in data.projects:
        if _one_line(project.name):
            tools = f" | {_one_line(project.tools)}" if _one_line(project.tools) else ""
            lines += [_one_line(project.name) + tools] + _bullets(project.bullets)
    if lines:
        sections.append(Section(name="projects", heading="Projects", lines=lines))
    lines = []
    for school in data.education:
        text = ", ".join(x for x in (_one_line(school.degree), _one_line(school.school)) if x)
        if text:
            lines.append(text + _dates(school.start, school.end))
    if lines:
        sections.append(Section(name="education", heading="Education", lines=lines))
    certs = [_one_line(c) for c in data.certifications if _one_line(c)]
    if certs:
        sections.append(Section(name="certifications", heading="Certifications", lines=certs))
    return ResumeDocument(sections=sections)
