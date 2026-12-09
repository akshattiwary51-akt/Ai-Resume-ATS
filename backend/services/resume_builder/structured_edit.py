"""Apply approved optimizer operations to the structured resume, not to plain text.

The optimizer works on line-addressable documents. Every line of a document built from structured data
knows which field it came from (render.to_document_with_refs), so an approved edit changes exactly that
bullet, summary line or description line. Everything else - other entries, ids, dates, custom sections,
hidden sections, section order - is left as it was. The result is checked: rendering the changed data must
give exactly the text the optimizer approved, otherwise nothing is returned and the caller says so."""
import logging
import re
from typing import Any, Dict, List, Optional

from backend.services.optimizer.document import Operation, OperationError, ResumeDocument, apply_operations
from backend.services.resume_builder import render
from backend.services.resume_builder.schema import BuilderResume

logger = logging.getLogger("ats_resume_scorer")
_MARKER = re.compile(r"^\s*[-•*–]\s+")
LIST_FIELDS = ("bullets", "details", "items")


class UnsupportedEdit(OperationError):
    """The line is built from several fields (a heading line, contact line, certification)."""


class StructureMismatch(RuntimeError):
    """Applying the edits to the structured data did not reproduce the approved text."""


def _plain(text: str) -> str:
    return _MARKER.sub("", text).strip()


def _container(resume: BuilderResume, ref: Dict[str, Any]):
    """The object that owns the field a ref points at."""
    if ref["section"] == "summary":
        return resume
    if ref["section"] == "skills":
        return resume
    if ref["list"] == "custom":
        return next(s for s in resume.custom_sections if s.id == ref["entry"])
    if ref["list"] == "records":
        section = next(s for s in resume.custom_sections if s.id == ref["custom"])
        return next(r for r in section.records if r.id == ref["entry"])
    return next(e for e in getattr(resume, ref["list"]) if e.id == ref["entry"])


def targets(resume: BuilderResume, document: ResumeDocument, refs) -> Dict[tuple, Dict[str, Any]]:
    """(section, section_index, line_index) -> ref, for lines that can be edited as one field."""
    out, seen = {}, {}
    for position, section in enumerate(document.sections):
        occurrence = seen.get(section.name, 0)
        seen[section.name] = occurrence + 1
        for line_index, ref in enumerate(refs[position]):
            if ref and ref["field"] in LIST_FIELDS + ("summary", "text", "description", "skills"):
                out[(section.name, occurrence, line_index)] = ref
    return out


def describe(ref: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What a suggestion is attached to, for the audit trail."""
    if not ref:
        return None
    return {"section_id": ref.get("custom") or ref["section"], "entry_id": ref.get("entry"),
            "field": ref["field"], "index": ref.get("index")}


def _lines_edit(owner, field: str, raw_index: int, text: Optional[str], insert_at: Optional[int] = None,
                marker: bool = False):
    lines = getattr(owner, field).splitlines()
    wrapped = (("- " if marker else "") + text) if text is not None else None
    if insert_at is not None:
        lines.insert(insert_at, wrapped)
    elif text is None:
        del lines[raw_index]
    else:
        lines[raw_index] = wrapped
    setattr(owner, field, "\n".join(lines))


def _raw_field(ref):
    return {"summary": "summary", "text": "text", "description": "description"}[ref["field"]]


def _apply_one(resume: BuilderResume, op: Operation, refs_at, neighbours) -> None:
    ref = refs_at.get(op.line_index) if op.type in ("replace_line", "remove_line") else None
    text = _plain(op.new_text) if op.type != "remove_line" else None
    if op.type in ("replace_line", "remove_line"):
        if not ref:
            raise UnsupportedEdit(f"{op.op_id}: this line is built from several fields and cannot be edited alone")
        owner = _container(resume, ref)
        if ref["field"] in LIST_FIELDS:
            items = getattr(owner, ref["field"])
            if text is None:
                del items[ref["index"]]
            else:
                items[ref["index"]] = text
        elif ref["field"] == "skills":
            if text is None:
                raise UnsupportedEdit(f"{op.op_id}: the skills line cannot be removed as one line")
            resume.skills = [s.strip() for s in text.split(",") if s.strip()]
        else:
            _lines_edit(owner, _raw_field(ref), ref["index"], text, marker=ref.get("marked", False))
        return
    # add_line: insert before op.line_index
    before, after = neighbours
    anchor = after if after and after["field"] in LIST_FIELDS + ("summary", "text", "description") else None
    if anchor:
        owner = _container(resume, anchor)
        if anchor["field"] in LIST_FIELDS:
            getattr(owner, anchor["field"]).insert(anchor["index"], text)
        else:
            _lines_edit(owner, _raw_field(anchor), 0, text, insert_at=anchor["index"], marker=anchor.get("marked", False))
        return
    if before and before["field"] in LIST_FIELDS:
        getattr(_container(resume, before), before["field"]).insert(before["index"] + 1, text)
    elif before and before["field"] == "head" and before.get("add_to"):
        owner = _container(resume, before)
        if before["add_to"] == "description":
            lines = owner.description.splitlines()
            owner.description = "\n".join(lines + ["- " + text])
        else:
            getattr(owner, before["add_to"]).insert(0, text)
    elif before and before["field"] in ("summary", "text", "description"):
        _lines_edit(_container(resume, before), _raw_field(before), 0, text, insert_at=before["index"] + 1,
                    marker=before.get("marked", False))
    else:
        raise UnsupportedEdit(f"{op.op_id}: a line cannot be added at this position without changing the structure")


def apply(resume: BuilderResume, operations: List[Operation]):
    """Returns (changed structured resume, changed document). Raises OperationError for operations that
    are invalid or unsupported, StructureMismatch if the result does not match the approved text."""
    document, refs = render.to_document_with_refs(resume)
    expected = apply_operations(document, operations)          # validates everything, all or nothing
    changed = resume.model_copy(deep=True)
    positions, seen = {}, {}
    for position, section in enumerate(document.sections):
        occurrence = seen.get(section.name, 0)
        seen[section.name] = occurrence + 1
        positions[(section.name, occurrence)] = position
    ordered = sorted((o for o in operations if o.type != "add_summary"),
                     key=lambda o: (o.line_index, o.type != "add_line"), reverse=True)
    for op in ordered:
        position = positions[(op.section, op.section_index)]
        line_refs = refs[position]
        refs_at = {i: r for i, r in enumerate(line_refs)}
        before = line_refs[op.line_index - 1] if 0 < op.line_index <= len(line_refs) else None
        after = line_refs[op.line_index] if op.line_index < len(line_refs) else None
        _apply_one(changed, op, refs_at, (before, after))
    for op in operations:
        if op.type == "add_summary":
            if changed.summary.strip():
                raise OperationError(f"{op.op_id}: a hidden summary exists; show it instead of adding another")
            changed.summary = _plain(op.new_text)
            changed.hidden_sections = [h for h in changed.hidden_sections if h != "summary"]
            changed.section_order = ["summary"] + [i for i in changed.section_order if i != "summary"]
    result = render.to_document(changed)
    if result.to_text() != expected.to_text():
        logger.error("Structured edit did not reproduce the approved text")
        raise StructureMismatch("The structured data does not match the approved text")
    return changed, result
