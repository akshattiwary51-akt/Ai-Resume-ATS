"""Drafts (editable, revisioned) and resume versions (finalized, immutable content).

A draft belongs to one user and can be autosaved many times. Finalizing a draft always inserts a
NEW version: no version is ever overwritten. Every read and write is filtered by user_id."""
import json
import os
import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional

from backend.services.optimizer import analysis
from backend.services.optimizer.document import ResumeDocument
from backend.services.optimizer.service import Conflict, NotFound, DecisionError, _document, _version, version_view
from backend.services.optimizer.store import VERSIONS, get_store
from backend.services.resume_builder import render, schema

MAX_NAME = 120


class RevisionConflict(Conflict):
    def __init__(self, current_revision: int):
        super().__init__("This draft was changed somewhere else since you loaded it.")
        self.current_revision = current_revision


class InvalidResume(ValueError):
    def __init__(self, found: List[Dict]):
        super().__init__("The resume has problems that must be fixed first.")
        self.issues = found


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(data: Dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def max_drafts() -> int:
    try:
        return max(1, int(os.getenv("BUILDER_MAX_DRAFTS", "50")))
    except ValueError:
        return 50


def _name(value: Optional[str], default: str) -> str:
    return (value or "").strip()[:MAX_NAME] or default


def status() -> Dict:
    """Is storage ready? Table names are logged by the store, not returned."""
    store = get_store()
    try:
        missing = store.missing_tables()
    except Exception:
        return {"ready": False, "message": "Resume storage cannot be reached right now."}
    if missing:
        from backend.services.optimizer.store import SETUP_MESSAGE, TABLE_MIGRATION, logger
        logger.error("Resume Builder migrations missing; absent tables: %s; run: %s", ", ".join(missing),
                     ", ".join(sorted({TABLE_MIGRATION.get(t, t) for t in missing})))
        return {"ready": False, "message": SETUP_MESSAGE}
    from backend.services.optimizer import export
    return {"ready": True, "message": "", "limits": schema.limits(),
            "exports": {"pdf": export.pdf_available(), "docx": {"available": True, "reason": ""}},
            "templates": {key: spec["label"] for key, spec in export.TEMPLATES.items()}}


# ------------------------------------------------------------------ drafts

def _draft_view(draft: Dict, include_data: bool = True) -> Dict:
    view = {k: draft[k] for k in ("id", "name", "revision", "status", "base_version_id", "finalized_version_id",
                                  "created_at", "updated_at", "last_autosave_at")}
    if include_data:
        view["data"] = draft["data"]
        view["issues"] = schema.issues(schema.BuilderResume.model_validate(draft["data"]))
        base = _text_only_base(draft)
        if base is not None:
            view["recovery"] = render.recovery_report(base, schema.BuilderResume.model_validate(draft["data"]))
    return view


def _text_only_base(draft: Dict):
    """The text-only version this draft was recovered from, as a document, if it was."""
    if not draft.get("base_version_id"):
        return None
    record = get_store().get(VERSIONS, draft["base_version_id"], draft["user_id"])
    if not record or record["data"].get("builder"):
        return None
    return _document(record)


def _draft(user_id: str, draft_id: str) -> Dict:
    draft = get_store().draft_get(draft_id, user_id)
    if not draft:
        raise NotFound("Draft not found")
    return draft


def _checked(data: Dict, raw_bytes: Optional[int] = None) -> Dict:
    return schema.parse_resume(data, raw_bytes).model_dump(mode="json")


def create_draft(user_id: str, data: Dict, name: str = "", client_key: Optional[str] = None,
                 base_version_id: Optional[str] = None, raw_bytes: Optional[int] = None) -> Dict:
    """Idempotent: repeating a request with the same client_key returns the draft already created."""
    store = get_store()
    if client_key and (existing := store.draft_by_key(user_id, client_key)):
        return {**_draft_view(existing), "created": False}
    if base_version_id:
        _version(user_id, base_version_id)
    if store.draft_count(user_id) >= max_drafts():
        raise DecisionError(f"You have {max_drafts()} unfinished drafts. Finish or delete one first.")
    now = _now()
    draft = {"id": uuid.uuid4().hex, "user_id": user_id, "base_version_id": base_version_id,
             "client_key": client_key, "name": _name(name, "Untitled resume"), "data": _checked(data, raw_bytes),
             "revision": 1, "status": "active", "finalized_version_id": None,
             "created_at": now, "updated_at": now, "last_autosave_at": now}
    try:
        store.draft_insert(draft)
    except Exception:
        # A concurrent request with the same key may have won the race.
        if client_key and (existing := store.draft_by_key(user_id, client_key)):
            return {**_draft_view(existing), "created": False}
        raise
    return {**_draft_view(draft), "created": True}


def list_drafts(user_id: str, limit: int = 20, offset: int = 0) -> List[Dict]:
    return [_draft_view(d, include_data=False) for d in get_store().draft_list(user_id, "active", limit, offset)]


def get_draft(user_id: str, draft_id: str) -> Dict:
    return _draft_view(_draft(user_id, draft_id))


def autosave(user_id: str, draft_id: str, revision: int, data: Optional[Dict] = None, name: Optional[str] = None,
             raw_bytes: Optional[int] = None) -> Dict:
    """Compare-and-set on the revision. A stale revision is refused, never silently overwritten;
    resending identical content changes nothing."""
    draft = _draft(user_id, draft_id)
    if draft["status"] != "active":
        raise Conflict("This draft has already been saved as a version.")
    if draft["revision"] != revision:
        raise RevisionConflict(draft["revision"])
    fields: Dict = {"updated_at": _now(), "last_autosave_at": _now()}
    new_data = _checked(data, raw_bytes) if data is not None else draft["data"]
    new_name = _name(name, draft["name"]) if name is not None else draft["name"]
    if _canonical(new_data) == _canonical(draft["data"]) and new_name == draft["name"]:
        return {**_draft_view(draft), "unchanged": True}
    fields.update(data=new_data, name=new_name)
    updated = get_store().draft_update(draft_id, user_id, revision, fields)
    if not updated:                      # lost a race between the check and the write
        current = get_store().draft_get(draft_id, user_id)
        raise RevisionConflict(current["revision"] if current else revision)
    return {**_draft_view(updated), "unchanged": False}


def delete_draft(user_id: str, draft_id: str) -> None:
    _draft(user_id, draft_id)
    get_store().draft_delete(draft_id, user_id)


def preview_data(data: Dict, raw_bytes: Optional[int] = None) -> Dict:
    resume = schema.parse_resume(data, raw_bytes)
    return {"label": "DRAFT PREVIEW - not a saved version and not exportable",
            "text": render.to_document(resume).to_text(), "issues": schema.issues(resume)}


def preview_draft(user_id: str, draft_id: str) -> Dict:
    draft = _draft(user_id, draft_id)
    resume = schema.BuilderResume.model_validate(draft["data"])
    return {"label": "DRAFT PREVIEW - not a saved version and not exportable",
            "text": render.to_document(resume).to_text(), "issues": schema.issues(resume)}


# ---------------------------------------------------------------- versions

def _number(record: Dict, by_id: Dict[str, Dict]) -> int:
    depth, current = 1, record
    while current["parent_id"] and current["parent_id"] in by_id and depth < 1000:
        current, depth = by_id[current["parent_id"]], depth + 1
    return depth


def _resume_view(record: Dict, by_id: Dict[str, Dict]) -> Dict:
    data = record["data"]
    view = version_view(record, include_text=False)
    view.update(version_number=_number(record, by_id), status=data.get("status", "final"),
                change_summary=data.get("change_summary", ""), source=data.get("source", "upload"),
                updated_at=data.get("updated_at", record["created_at"]), editable_structure=bool(data.get("builder")))
    return view


def _insert_version(user_id: str, parent_id: Optional[str], name: str, document: ResumeDocument,
                    builder_data: Optional[Dict], change_summary: str, source: str, target_role: str = "",
                    recovered: bool = False) -> str:
    evaluation = analysis.evaluate(document.scoring_text())
    version_id = uuid.uuid4().hex
    now = _now()
    get_store().insert(VERSIONS, version_id, user_id, {
        "name": _name(name, "Resume"), "target_role": target_role[:120], "target_company": "", "mode": None,
        "approved_changes": [], "ats_score": evaluation["scores"]["overall_score"], "job_match_score": None,
        "job_description": "", "document": document.model_dump(), "builder": builder_data,
        "change_summary": change_summary[:300], "status": "final", "source": source, "updated_at": now,
        "structure": "structured" if builder_data else "text_only",
        "structure_origin": "recovered_from_text_and_approved" if recovered else "entered_or_copied",
        "source_version_id": parent_id},
        parent_id=parent_id)
    return version_id


class RecoveryReviewRequired(Conflict):
    pass


def finalize(user_id: str, draft_id: str, revision: int, name: Optional[str] = None,
             change_summary: str = "", target_role: str = "", approve_recovery: bool = False) -> Dict:
    """Turn a draft into a new version. The parent (the version the draft was opened from) is untouched."""
    draft = _draft(user_id, draft_id)
    if draft["status"] != "active":
        if draft["finalized_version_id"]:          # a repeated request: report the version already made
            return {"version": get_resume(user_id, draft["finalized_version_id"]), "already_saved": True}
        raise Conflict("This draft is not active.")
    if draft["revision"] != revision:
        raise RevisionConflict(draft["revision"])
    resume = schema.BuilderResume.model_validate(draft["data"])
    if errors := schema.blocking(schema.issues(resume)):
        raise InvalidResume(errors)
    recovered = _text_only_base(draft) is not None
    if recovered and not approve_recovery:
        raise RecoveryReviewRequired("This resume was rebuilt from plain text. Review the recovered sections "
                                     "and confirm before saving it as a version.")
    document = render.to_document(resume)
    if not document.sections:
        raise InvalidResume([{"path": "resume", "message": "The resume has no content to save.", "severity": "error"}])
    parent = draft["base_version_id"] if draft["base_version_id"] and get_store().get(VERSIONS, draft["base_version_id"], user_id) else None
    version_id = _insert_version(user_id, parent, name or draft["name"], document, resume.model_dump(mode="json"),
                                 change_summary or ("Created in Resume Builder" if not parent else "Edited in Resume Builder"),
                                 "builder", target_role, recovered=recovered)
    done = get_store().draft_update(draft_id, user_id, revision,
                                    {"status": "finalized", "finalized_version_id": version_id, "updated_at": _now()})
    if not done:                         # another finalize won: remove ours so there is exactly one version
        get_store().delete(VERSIONS, version_id, user_id)
        latest = get_store().draft_get(draft_id, user_id)
        if latest and latest["finalized_version_id"]:
            return {"version": get_resume(user_id, latest["finalized_version_id"]), "already_saved": True}
        raise RevisionConflict(latest["revision"] if latest else revision)
    return {"version": get_resume(user_id, version_id), "already_saved": False}


def list_resumes(user_id: str, limit: int = 20, offset: int = 0) -> List[Dict]:
    everything = get_store().list(VERSIONS, user_id, 1000, 0)
    by_id = {r["id"]: r for r in everything}
    return [_resume_view(r, by_id) for r in everything[offset: offset + limit]]


def _by_id(user_id: str) -> Dict[str, Dict]:
    return {r["id"]: r for r in get_store().list(VERSIONS, user_id, 1000, 0)}


def get_resume(user_id: str, resume_id: str) -> Dict:
    record = _version(user_id, resume_id)
    view = _resume_view(record, _by_id(user_id))
    view["text"] = _document(record).to_text()
    return view


def _editable(record: Dict) -> Dict:
    """Structured data of a version. Uploaded or optimized versions are converted without losing lines."""
    if record["data"].get("builder"):
        return schema.BuilderResume.model_validate(record["data"]["builder"]).model_dump(mode="json")
    return render.from_document(_document(record)).model_dump(mode="json")


def edit(user_id: str, resume_id: str) -> Dict:
    """Open a saved version for editing as a draft. Reuses the draft already open for it."""
    record = _version(user_id, resume_id)
    existing = get_store().draft_list(user_id, "active", 1, 0, base_version_id=resume_id)
    if existing:
        return {**_draft_view(existing[0]), "created": False, "imported": False}
    created = create_draft(user_id, _editable(record), record["data"].get("name", "Resume"), None, resume_id)
    return {**created, "imported": not record["data"].get("builder")}


def duplicate(user_id: str, resume_id: str, name: Optional[str] = None) -> Dict:
    record = _version(user_id, resume_id)
    label = _name(name, f"Copy of {record['data'].get('name', 'resume')}"[:MAX_NAME])
    new_id = _insert_version(user_id, resume_id, label, _document(record), record["data"].get("builder"),
                             "Duplicate of " + record["data"].get("name", "a resume"), "duplicate",
                             record["data"].get("target_role", ""))
    return get_resume(user_id, new_id)


def restore(user_id: str, resume_id: str) -> Dict:
    """Make a new version with the content of an old one. Nothing is deleted or changed."""
    record = _version(user_id, resume_id)
    number = _number(record, _by_id(user_id))
    new_id = _insert_version(user_id, resume_id, record["data"].get("name", "Resume"), _document(record),
                             record["data"].get("builder"), f"Restored from version {number}", "restore",
                             record["data"].get("target_role", ""))
    return get_resume(user_id, new_id)


def rename(user_id: str, resume_id: str, name: str) -> Dict:
    record = _version(user_id, resume_id)
    if not name.strip():
        raise DecisionError("Enter a name.")
    data = {**record["data"], "name": _name(name, "Resume"), "updated_at": _now()}
    get_store().update(VERSIONS, resume_id, user_id, data)
    return get_resume(user_id, resume_id)


def later_versions(user_id: str, resume_id: str) -> int:
    versions = get_store().list(VERSIONS, user_id, 1000, 0)
    doomed = [resume_id]
    for current in doomed:
        doomed += [v["id"] for v in versions if v["parent_id"] == current]
    return len(doomed) - 1
