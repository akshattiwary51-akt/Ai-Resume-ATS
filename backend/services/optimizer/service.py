"""Optimization workflow: originals, sessions, decisions, versions."""
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from backend.services.optimizer import analysis, suggestions
from backend.services.optimizer.document import (
    Operation, OperationError, ResumeDocument, apply_operations, parse_document,
)
from backend.services.optimizer.fact_guard import check_facts
from backend.services.optimizer.store import SESSIONS, VERSIONS, get_store


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    pass


class DecisionError(ValueError):
    pass


def _new_id() -> str:
    return uuid.uuid4().hex


def _version(user_id: str, version_id: str) -> Dict:
    record = get_store().get(VERSIONS, version_id, user_id)
    if not record:
        raise NotFound("Resume version not found")
    return record


def _session(user_id: str, session_id: str) -> Dict:
    record = get_store().get(SESSIONS, session_id, user_id)
    if not record:
        raise NotFound("Optimization session not found")
    return record


def _builder(version: Dict):
    """The structured resume of a version, or None for text-only (uploaded, legacy) versions."""
    data = version["data"].get("builder")
    if not data:
        return None
    from backend.services.resume_builder.schema import BuilderResume
    return BuilderResume.model_validate(data)


def _document(version: Dict) -> ResumeDocument:
    """Plain text is derived from the structured data whenever there is any; the stored copy is only
    used for versions that have no structure."""
    resume = _builder(version)
    if resume is not None:
        from backend.services.resume_builder import render
        return render.to_document(resume)
    return ResumeDocument.model_validate(version["data"]["document"])


def version_view(record: Dict, include_text: bool = True) -> Dict:
    data = {k: v for k, v in record["data"].items() if k not in ("document", "job_description", "builder")}
    data.update(version_id=record["id"], parent_id=record["parent_id"], created_at=record["created_at"],
                structure="structured" if record["data"].get("builder") else "text_only")
    if include_text:
        data["text"] = _document(record).to_text()
        data["job_description"] = record["data"].get("job_description", "")
    return data


def overview(user_id: str, version_id: str, jd_text: str = "") -> Dict:
    document = _document(_version(user_id, version_id))
    evaluation = analysis.evaluate(document.scoring_text(), jd_text or None)
    requirements = analysis.match_requirements(evaluation, jd_text) if jd_text else []
    job = evaluation["scores"]["job_match"]
    return {"ats_score": evaluation["scores"]["overall_score"],
            "job_match_score": job["score"] if job else None,
            "requirements": requirements,
            "recommendations": analysis.recommendations(document, evaluation, requirements)}


def create_original(user_id: str, resume_text: str, name: str = "Original", document: Optional[ResumeDocument] = None) -> str:
    document = document or parse_document(resume_text)
    if not document.sections:
        raise DecisionError("The resume has no text to optimize")
    evaluation = analysis.evaluate(document.scoring_text())
    version_id = _new_id()
    get_store().insert(VERSIONS, version_id, user_id, {
        "name": name[:120] or "Original", "target_role": "", "target_company": "", "mode": None,
        "approved_changes": [], "ats_score": evaluation["scores"]["overall_score"],
        "job_match_score": None, "job_description": "", "document": document.model_dump()})
    return version_id


def list_versions(user_id: str) -> List[Dict]:
    return [version_view(r, include_text=False) for r in get_store().list(VERSIONS, user_id)]


def get_version(user_id: str, version_id: str) -> Dict:
    return version_view(_version(user_id, version_id))


def get_document(user_id: str, version_id: str) -> ResumeDocument:
    return _document(_version(user_id, version_id))


def parent_of(user_id: str, version_id: str) -> Dict:
    """Going back never deletes or rewrites anything: it returns the parent."""
    record = _version(user_id, version_id)
    if not record["parent_id"]:
        raise Conflict("This is already the original version")
    return get_version(user_id, record["parent_id"])


def create_session(user_id: str, version_id: str, mode: str, jd_text: str, preferences: Dict,
                   use_ai: bool) -> Dict:
    record = _version(user_id, version_id)
    document = _document(record)
    result = suggestions.generate(document, mode, jd_text, preferences, use_ai)
    result["skipped_unmapped"] = _attach_targets(_builder(record), result["suggestions"])
    session_id = _new_id()
    get_store().insert(SESSIONS, session_id, user_id, {
        "version_id": version_id, "mode": mode, "job_description": jd_text,
        "target_role": preferences.get("target_role", ""),
        "target_company": preferences.get("target_company", ""),
        "suggestions": result["suggestions"], "decisions": []}, parent_id=version_id)
    return {"session_id": session_id, "version_id": version_id, "mode": mode,
            **result, **overview(user_id, version_id, jd_text)}


def _attach_targets(resume, items: List[Dict]) -> int:
    """For structured versions, tie each suggestion to the section/entry/field it edits, and drop the ones
    that could only be applied by rewriting several fields as text. Returns how many were dropped."""
    if resume is None:
        return 0
    from backend.services.resume_builder import render, structured_edit
    document, refs = render.to_document_with_refs(resume)
    lookup = structured_edit.targets(resume, document, refs)
    kept, dropped = [], 0
    for item in items:
        op = Operation.model_validate(item["operation"])
        try:
            structured_edit.apply(resume, [op])
        except (OperationError, structured_edit.StructureMismatch):
            dropped += 1
            continue
        ref = lookup.get((op.section, op.section_index, op.line_index)) if op.type in ("replace_line", "remove_line") else None
        item["target"] = structured_edit.describe(ref)
        kept.append(item)
    items[:] = kept
    return dropped


def regenerate(user_id: str, session_id: str, suggestion_id: str, action: str, user_facts: str,
               use_ai: bool) -> Dict:
    record = _session(user_id, session_id)
    if record["applied"]:
        raise Conflict("This session was already applied; generate new suggestions")
    data = record["data"]
    for index, suggestion in enumerate(data["suggestions"]):
        if suggestion["id"] == suggestion_id:
            updated, ai_status = suggestions.regenerate(
                suggestion, data["mode"], action, data["job_description"], user_facts, use_ai)
            data["suggestions"][index] = updated
            get_store().update(SESSIONS, session_id, user_id, data)
            return {"suggestion": updated, "ai_status": ai_status}
    raise NotFound("Suggestion not found")


def _operations(data: Dict, document: ResumeDocument, decisions: List[Dict]) -> List[Operation]:
    """Turn explicit user decisions into operations. No decision means no change."""
    by_id = {s["id"]: s for s in data["suggestions"]}
    operations, seen, unconfirmed = [], set(), []
    for decision in decisions:
        sid = decision["suggestion_id"]
        if sid not in by_id:
            raise DecisionError(f"Unknown suggestion: {sid}")
        if sid in seen:
            raise DecisionError(f"Suggestion {sid} has more than one decision")
        seen.add(sid)
        if decision["decision"] == "reject":
            continue
        suggestion = by_id[sid]
        operation = Operation.model_validate(suggestion["operation"])
        if decision["decision"] == "edit":
            text = (decision.get("edited_text") or "").strip()
            if not text:
                raise DecisionError(f"Suggestion {sid}: edited text is empty")
            if operation.type == "remove_line":
                operation = operation.model_copy(update={"type": "replace_line"})
            operation = operation.model_copy(update={"new_text": text})
            sources = (document.to_text() if suggestion["section"] == "summary" else suggestion["original"])
            added = check_facts(text, sources)["blocking"]
            if added and not decision.get("confirmed"):
                unconfirmed.append(f"{sid}: your edit adds {'; '.join(added[:5])}")
        elif suggestion["review_status"] == "needs_confirmation" and not decision.get("confirmed"):
            unconfirmed.append(f"{sid}: confirm these words are accurate: "
                               f"{', '.join(suggestion['unverified_words'][:8])}")
        operations.append(operation)
    if unconfirmed:
        raise DecisionError("Confirmation required. " + " | ".join(unconfirmed))
    return operations


def _prepare(user_id: str, session_id: str, decisions: List[Dict]):
    record = _session(user_id, session_id)
    data = record["data"]
    base = _document(_version(user_id, data["version_id"]))
    operations = _operations(data, base, decisions)
    changed = apply_operations(base, operations)
    return record, data, base, operations, changed


def preview(user_id: str, session_id: str, decisions: List[Dict]) -> Dict:
    _, data, base, operations, changed = _prepare(user_id, session_id, decisions)
    return {"text": changed.to_text(), "changes": len(operations),
            "comparison": analysis.compare(base, changed, data["job_description"] or None)}


def apply(user_id: str, session_id: str, decisions: List[Dict], version_name: str) -> Dict:
    record, data, base, operations, changed = _prepare(user_id, session_id, decisions)
    if not operations:
        raise DecisionError("No suggestion was accepted, so there is nothing to apply")
    source = _version(user_id, data["version_id"])
    resume, structure, note = _builder(source), "text_only", ""
    new_resume = None
    if resume is not None:
        from backend.services.resume_builder import structured_edit
        try:
            new_resume, changed = structured_edit.apply(resume, operations)
            structure = "structured"
        except structured_edit.StructureMismatch:
            # Never lose the edit and never pretend the structure survived: save text and say so.
            structure, note = "text_only", "The structure could not be kept for this change; saved as text."
        except OperationError as exc:
            raise DecisionError(str(exc))
    store = get_store()
    if record["applied"] or not store.set_applied(SESSIONS, session_id, user_id, True):
        raise Conflict("This session was already applied")
    try:
        comparison = analysis.compare(base, changed, data["job_description"] or None)
        version_id = _new_id()
        name = version_name.strip() or f"{data['target_role'] or 'Optimized'} resume"
        by_id = {s["id"]: s for s in data["suggestions"]}
        now = datetime.now(timezone.utc).isoformat()
        accepted = [{"section": o.section, "type": o.type, "before": o.original,
                     "after": "" if o.type == "remove_line" else o.new_text,
                     "target": by_id.get(o.op_id, {}).get("target")} for o in operations]
        rejected = [{"section": by_id[d["suggestion_id"]]["section"], "before": by_id[d["suggestion_id"]]["original"],
                     "proposed": by_id[d["suggestion_id"]]["proposed"]}
                    for d in decisions if d["decision"] == "reject" and d["suggestion_id"] in by_id]
        store.insert(VERSIONS, version_id, user_id, {
            "name": name[:120], "target_role": data["target_role"], "target_company": data["target_company"],
            "mode": data["mode"], "job_description": data["job_description"],
            "approved_changes": accepted, "rejected_changes": rejected,
            "ats_score": comparison["ats_after"], "job_match_score": comparison["job_after"],
            "document": changed.model_dump(),
            "builder": new_resume.model_dump(mode="json") if new_resume is not None else None,
            "structure": structure, "structure_note": note, "source": "optimizer",
            "source_version_id": data["version_id"], "updated_at": now,
            "change_summary": f"Optimized ({data['mode']}): {len(operations)} change(s) accepted",
            "status": "final",
            "optimization": {"session_id": session_id, "mode": data["mode"], "applied_at": now}},
            parent_id=data["version_id"])
    except Exception:
        store.set_applied(SESSIONS, session_id, user_id, False)     # roll back
        raise
    data["decisions"] = decisions
    data["decided_at"] = datetime.now(timezone.utc).isoformat()
    store.update(SESSIONS, session_id, user_id, data)
    return {"version": get_version(user_id, version_id), "comparison": comparison}


def compare_versions(user_id: str, base_id: str, other_id: str, jd_text: str = "") -> Dict:
    base, other = _version(user_id, base_id), _version(user_id, other_id)
    jd = jd_text or other["data"].get("job_description") or base["data"].get("job_description")
    return analysis.compare(_document(base), _document(other), jd or None)


def document_of(user_id: str, version_id: str):
    record = _version(user_id, version_id)
    return record["data"]["name"], _document(record)


def delete_version(user_id: str, version_id: str) -> int:
    """Delete a version, its descendants and their sessions."""
    _version(user_id, version_id)
    store = get_store()
    versions = store.list(VERSIONS, user_id)
    doomed = [version_id]
    for current in doomed:
        doomed += [v["id"] for v in versions if v["parent_id"] == current]
    for session in store.list(SESSIONS, user_id):
        if session["data"]["version_id"] in doomed:
            store.delete(SESSIONS, session["id"], user_id)
    for current in reversed(doomed):
        store.delete(VERSIONS, current, user_id)
    return len(doomed)


def delete_all(user_id: str) -> int:
    count = 0
    store = get_store()
    # Loop because list() is paged.
    for table in (SESSIONS, VERSIONS):
        while records := store.list(table, user_id):
            for record in records:
                store.delete(table, record["id"], user_id)
            count += len(records)
    return count
