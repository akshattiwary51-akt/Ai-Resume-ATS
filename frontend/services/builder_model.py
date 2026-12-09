"""Plain-data helpers for the Resume Builder screen. No Streamlit here, so they can be unit-tested.

Every entry and section has a stable id: reordering, duplicating or deleting one entry never
changes another, and widget state is keyed by id, not by position."""
import copy
import hashlib
import json
import uuid
from typing import Any, Dict, List, Optional

STANDARD = ["summary", "skills", "experience", "projects", "education", "certifications"]
TITLES = {"summary": "Professional Summary", "skills": "Skills", "experience": "Work Experience",
          "projects": "Projects", "education": "Education", "certifications": "Certifications"}
PRESETS = {"Awards": "bullets", "Publications": "records", "Research": "records", "Leadership": "records",
           "Volunteering": "records", "Open Source Contributions": "records", "Coursework": "bullets",
           "Languages": "text", "Interests": "text", "Professional Memberships": "bullets", "Patents": "records",
           "Achievements": "bullets", "Extracurricular Activities": "bullets", "References": "text",
           "Custom section": "text"}
LISTS = ("experience", "projects", "education", "certifications", "custom_sections")


def new_id() -> str:
    return uuid.uuid4().hex[:16]


def empty_date() -> Dict[str, Any]:
    return {"year": None, "month": None, "day": None, "text": None}


def blank() -> Dict[str, Any]:
    return {"schema_version": 2,
            "contact": {"name": "", "email": "", "phone": "", "location": "", "links": [], "extra_lines": []},
            "summary": "", "skills": [], "experience": [], "projects": [], "education": [], "certifications": [],
            "custom_sections": [], "section_order": list(STANDARD), "hidden_sections": []}


def new_entry(kind: str, title: str = "", section_type: str = "bullets") -> Dict[str, Any]:
    i = new_id()
    return {
        "experience": {"id": i, "title": "", "company": "", "location": "", "start": empty_date(),
                       "end": empty_date(), "is_current": False, "bullets": []},
        "projects": {"id": i, "name": "", "technologies": [], "links": [], "bullets": []},
        "education": {"id": i, "degree": "", "school": "", "location": "", "start": empty_date(),
                      "end": empty_date(), "is_current": False, "expected": empty_date(), "details": []},
        "certifications": {"id": i, "name": "", "issuer": "", "issued": empty_date(), "expires": empty_date(), "url": ""},
        "records": {"id": i, "title": "", "organization": "", "start": empty_date(), "end": empty_date(),
                    "is_current": False, "description": ""},
        "custom_sections": {"id": i, "title": title, "type": section_type, "text": "", "items": [], "records": [],
                            "visible": True},
    }[kind]


def canonical(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def digest(data: Any) -> str:
    return hashlib.sha1(canonical(data).encode()).hexdigest()


def reid(item: Dict[str, Any]) -> Dict[str, Any]:
    """A deep copy with fresh ids (including nested records), for 'duplicate'."""
    clone = copy.deepcopy(item)
    clone["id"] = new_id()
    for record in clone.get("records", []):
        record["id"] = new_id()
    return clone


def index_of(items: List[Dict[str, Any]], item_id: str) -> Optional[int]:
    return next((n for n, x in enumerate(items) if x["id"] == item_id), None)


def move(items: List[Any], item_id: str, delta: int) -> None:
    """Swap with a neighbour. Items are plain dicts (by id) or, for section ids, plain strings."""
    ids = [x if isinstance(x, str) else x["id"] for x in items]
    if item_id in ids:
        at, to = ids.index(item_id), ids.index(item_id) + delta
        if 0 <= to < len(items):
            items[at], items[to] = items[to], items[at]


def all_sections(data: Dict[str, Any]) -> List[str]:
    """Section ids in the user's order, repaired so none is missing or repeated."""
    valid = STANDARD + [s["id"] for s in data["custom_sections"]]
    order = [i for i in dict.fromkeys(data["section_order"]) if i in valid]
    return order + [i for i in valid if i not in order]


def section_title(data: Dict[str, Any], section_id: str) -> str:
    if section_id in TITLES:
        return TITLES[section_id]
    section = next((s for s in data["custom_sections"] if s["id"] == section_id), None)
    return (section["title"] if section else "") or "Untitled section"


# ---------------------------------------------------------------- conflict resolution by section

PARTS = ["contact", "summary", "skills", "experience", "projects", "education", "certifications"]


def diff_sections(mine: Dict[str, Any], theirs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The parts of the resume that differ between two copies: standard sections, 'layout' (order and
    hidden sections) and each custom section by id."""
    out = []
    for key in PARTS:
        if canonical(mine.get(key)) != canonical(theirs.get(key)):
            out.append({"key": key, "title": TITLES.get(key, "Contact")})
    if canonical([mine.get("section_order"), mine.get("hidden_sections")]) != \
            canonical([theirs.get("section_order"), theirs.get("hidden_sections")]):
        out.append({"key": "layout", "title": "Section order and visibility"})
    mine_c = {s["id"]: s for s in mine.get("custom_sections", [])}
    theirs_c = {s["id"]: s for s in theirs.get("custom_sections", [])}
    for sid in list(mine_c) + [i for i in theirs_c if i not in mine_c]:
        if canonical(mine_c.get(sid)) != canonical(theirs_c.get(sid)):
            title = (mine_c.get(sid) or theirs_c.get(sid))["title"] or "Untitled section"
            out.append({"key": sid, "title": f"{title} (additional section)"})
    return out


def merge_sections(mine: Dict[str, Any], theirs: Dict[str, Any], choices: Dict[str, str]) -> Dict[str, Any]:
    """Start from my copy; for each part where choices[key] == 'theirs', take the saved copy's version."""
    merged = copy.deepcopy(mine)
    for key in PARTS:
        if choices.get(key) == "theirs":
            merged[key] = copy.deepcopy(theirs.get(key))
    if choices.get("layout") == "theirs":
        merged["section_order"] = copy.deepcopy(theirs.get("section_order"))
        merged["hidden_sections"] = copy.deepcopy(theirs.get("hidden_sections"))
    mine_c = {s["id"]: s for s in mine.get("custom_sections", [])}
    theirs_c = {s["id"]: s for s in theirs.get("custom_sections", [])}
    result = {}
    for sid in list(mine_c) + [i for i in theirs_c if i not in mine_c]:
        side = theirs_c if choices.get(sid) == "theirs" else mine_c
        if sid in side:
            result[sid] = copy.deepcopy(side[sid])
    merged["custom_sections"] = list(result.values())
    merged["section_order"] = all_sections(merged)
    return merged
