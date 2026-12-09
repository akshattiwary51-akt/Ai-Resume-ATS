"""HTTP layer for Resume Builder 2.0. Business logic is in backend/services/resume_builder."""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.rate_limit import limit
from backend.services.optimizer import service as optimizer_service
from backend.services.optimizer.store import SchemaMissingError, StoreError
from backend.services.resume_builder import schema, service

logger = logging.getLogger("ats_resume_scorer")

# First match wins: subclasses before their bases.
ERRORS = ((service.RevisionConflict, 409), (service.RecoveryReviewRequired, 409), (service.InvalidResume, 422), (optimizer_service.NotFound, 404),
          (optimizer_service.Conflict, 409), (optimizer_service.DecisionError, 422),
          (SchemaMissingError, 503), (StoreError, 503), (ValueError, 422))


def _detail(exc: Exception):
    if isinstance(exc, service.RevisionConflict):
        return {"code": "revision_conflict", "message": str(exc), "current_revision": exc.current_revision}
    if isinstance(exc, service.InvalidResume):
        return {"code": "invalid_resume", "message": str(exc), "issues": exc.issues}
    if isinstance(exc, service.RecoveryReviewRequired):
        return {"code": "recovery_review_required", "message": str(exc)}
    if isinstance(exc, SchemaMissingError):
        return {"code": "schema_missing", "message": str(exc)}
    return str(exc)


class ControlledErrorRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except tuple(kind for kind, _ in ERRORS) as exc:
                code = next(c for kind, c in ERRORS if isinstance(exc, kind))
                if code == 503 and not isinstance(exc, SchemaMissingError):
                    logger.error("Resume Builder storage error: %s", type(exc).__name__)
                raise HTTPException(code, _detail(exc))
        return wrapped


router = APIRouter(prefix="/api/v1/resume-builder", tags=["Resume Builder"], route_class=ControlledErrorRoute)


def size_guard(request: Request) -> int:
    """Reject oversized bodies before they are parsed. Returns the declared size."""
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > schema.limits()["payload_bytes"]:
        raise HTTPException(413, "The resume is larger than the allowed size.")
    return declared


class DraftCreate(BaseModel):
    data: Dict[str, Any] = Field(default_factory=dict)
    name: str = Field("", max_length=schema.limits()["line_chars"])
    client_key: Optional[str] = Field(None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class DraftUpdate(BaseModel):
    revision: int = Field(ge=1)
    data: Optional[Dict[str, Any]] = None
    name: Optional[str] = Field(None, max_length=200)


class Finalize(BaseModel):
    revision: int = Field(ge=1)
    name: Optional[str] = Field(None, max_length=200)
    change_summary: str = Field("", max_length=300)
    target_role: str = Field("", max_length=120)
    approve_recovery: bool = False


class Rename(BaseModel):
    name: str = Field(max_length=200)


class Duplicate(BaseModel):
    name: Optional[str] = Field(None, max_length=200)


@router.get("/status")
def storage_status(user_id: str = Depends(get_current_user)):
    return service.status()


class PreviewRequest(BaseModel):
    data: Dict[str, Any] = Field(default_factory=dict)


@router.post("/preview", dependencies=[limit("autosave")])
def preview(body: PreviewRequest, size: int = Depends(size_guard), user_id: str = Depends(get_current_user)):
    """Preview and check unsaved data. Nothing is stored."""
    return service.preview_data(body.data, size or None)


@router.post("/drafts", status_code=201, dependencies=[limit("heavy")])
def create_draft(body: DraftCreate, size: int = Depends(size_guard), user_id: str = Depends(get_current_user)):
    return service.create_draft(user_id, body.data, body.name, body.client_key, None, size or None)


@router.get("/drafts")
def list_drafts(limit_rows: int = Query(20, alias="limit", ge=1, le=100), offset: int = Query(0, ge=0),
                user_id: str = Depends(get_current_user)):
    return service.list_drafts(user_id, limit_rows, offset)


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, user_id: str = Depends(get_current_user)):
    return service.get_draft(user_id, draft_id)


@router.patch("/drafts/{draft_id}", dependencies=[limit("autosave")])
def autosave_draft(draft_id: str, body: DraftUpdate, size: int = Depends(size_guard),
                   user_id: str = Depends(get_current_user)):
    return service.autosave(user_id, draft_id, body.revision, body.data, body.name, size or None)


@router.delete("/drafts/{draft_id}")
def delete_draft(draft_id: str, user_id: str = Depends(get_current_user)):
    service.delete_draft(user_id, draft_id)
    return {"deleted": True}


@router.get("/drafts/{draft_id}/preview")
def preview_draft(draft_id: str, user_id: str = Depends(get_current_user)):
    return service.preview_draft(user_id, draft_id)


@router.post("/drafts/{draft_id}/finalize", status_code=201, dependencies=[limit("heavy")])
def finalize_draft(draft_id: str, body: Finalize, user_id: str = Depends(get_current_user)):
    return service.finalize(user_id, draft_id, body.revision, body.name, body.change_summary, body.target_role,
                            body.approve_recovery)


@router.get("/resumes")
def list_resumes(limit_rows: int = Query(20, alias="limit", ge=1, le=100), offset: int = Query(0, ge=0),
                 user_id: str = Depends(get_current_user)):
    return service.list_resumes(user_id, limit_rows, offset)


@router.get("/resumes/{resume_id}")
def get_resume(resume_id: str, user_id: str = Depends(get_current_user)):
    return service.get_resume(user_id, resume_id)


@router.post("/resumes/{resume_id}/edit", status_code=201, dependencies=[limit("heavy")])
def edit_resume(resume_id: str, user_id: str = Depends(get_current_user)):
    return service.edit(user_id, resume_id)


@router.post("/resumes/{resume_id}/duplicate", status_code=201, dependencies=[limit("heavy")])
def duplicate_resume(resume_id: str, body: Duplicate = Duplicate(), user_id: str = Depends(get_current_user)):
    return service.duplicate(user_id, resume_id, body.name)


@router.post("/resumes/{resume_id}/restore", status_code=201, dependencies=[limit("heavy")])
def restore_resume(resume_id: str, user_id: str = Depends(get_current_user)):
    return service.restore(user_id, resume_id)


@router.patch("/resumes/{resume_id}")
def rename_resume(resume_id: str, body: Rename, user_id: str = Depends(get_current_user)):
    return service.rename(user_id, resume_id, body.name)


@router.delete("/resumes/{resume_id}")
def delete_resume(resume_id: str, cascade: bool = Query(False), user_id: str = Depends(get_current_user)):
    """Refuses to delete a version that later versions were made from, unless cascade=true."""
    later = service.later_versions(user_id, resume_id)
    if later and not cascade:
        raise optimizer_service.Conflict(
            f"{later} later version(s) were made from this one. Delete with cascade=true to remove them too.")
    return {"deleted": optimizer_service.delete_version(user_id, resume_id)}
