"""HTTP layer for the optimizer. All logic is in backend/services/optimizer."""
import logging
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.rate_limit import limit
from backend.core.config import MAX_FILE_SIZE_BYTES
from backend.services.optimizer import export, llm, service
from backend.services.optimizer.document import OperationError, StaleOperationError
from backend.services.optimizer.rules import ACTIONS
from backend.services.optimizer.store import StoreError
from backend.services import career
from backend.services.optimizer import builder
from backend.services.optimizer import blank_template as blank_template_module
from backend.services.optimizer.document import place_links
from backend.services.resume_parser import (FileParsingError, FileValidationError,
                                            _extract_pdf_hyperlinks, parse_resume_file)

logger = logging.getLogger("ats_resume_scorer")

# First match wins, so subclasses come before their bases.
ERRORS = ((service.NotFound, 404), (service.Conflict, 409), (StaleOperationError, 409),
          (OperationError, 422), (service.DecisionError, 422), (FileValidationError, 400),
          (FileParsingError, 422), (export.PdfUnavailable, 503), (export.ExportError, 500), (StoreError, 503), (ValueError, 422))


class ControlledErrorRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except tuple(kind for kind, _ in ERRORS) as exc:
                status = next(code for kind, code in ERRORS if isinstance(exc, kind))
                raise HTTPException(status, getattr(exc, "user_message", None) or str(exc))
        return wrapped


router = APIRouter(prefix="/api/v1/optimizer", tags=["Optimizer"], route_class=ControlledErrorRoute)

Mode = Literal["conservative", "balanced", "keyword"]
Style = Literal["professional", "technical", "concise", "fresher", "experienced", "job_specific"]


class SuggestionsRequest(BaseModel):
    version_id: str = Field(max_length=64)
    mode: Mode = "balanced"
    job_description: str = Field("", max_length=20000)
    target_role: str = Field("", max_length=120)
    target_company: str = Field("", max_length=120)
    summary_style: Optional[Style] = None
    extra_facts: str = Field("", max_length=1000)
    use_ai: bool = False


class RegenerateRequest(BaseModel):
    session_id: str = Field(max_length=64)
    suggestion_id: str = Field(max_length=64)
    action: Literal[ACTIONS]
    user_facts: str = Field("", max_length=1000)
    use_ai: bool = False


class Decision(BaseModel):
    suggestion_id: str = Field(max_length=64)
    decision: Literal["accept", "reject", "edit"]
    edited_text: Optional[str] = Field(None, max_length=600)
    confirmed: bool = False


class PreviewRequest(BaseModel):
    session_id: str = Field(max_length=64)
    decisions: List[Decision] = Field(max_length=100)


class ApplyRequest(PreviewRequest):
    version_name: str = Field("", max_length=120)


class RevertRequest(BaseModel):
    version_id: str = Field(max_length=64)


# Plain `def` handlers run in a thread pool, so scoring does not block the event loop.

@router.get("/status")
def status(user_id: str = Depends(get_current_user)):
    return {"ai_available": llm.is_available(), "actions": ACTIONS, "templates": list(export.TEMPLATES)}


@router.post("/analyze", status_code=201, dependencies=[limit("heavy")])
def analyze(resume: UploadFile = File(...), job_description: str = Form("", max_length=20000),
            name: str = Form("Original", max_length=120), user_id: str = Depends(get_current_user)):
    data = resume.file.read(MAX_FILE_SIZE_BYTES + 1)
    text, _ = parse_resume_file(data, resume.filename or "resume")
    if (resume.filename or "").lower().endswith(".pdf"):
        text = place_links(text, _extract_pdf_hyperlinks(data))
    version_id = service.create_original(user_id, text, name)
    return {"version": service.get_version(user_id, version_id),
            **service.overview(user_id, version_id, job_description.strip())}


@router.post("/build", status_code=201, dependencies=[limit("heavy")])
def build_resume(body: builder.BuilderInput, name: str = "Built resume", user_id: str = Depends(get_current_user)):
    """Save a resume typed into the builder as a new version; nothing is generated."""
    found = builder.problems(body)
    if found:
        raise HTTPException(status_code=422, detail=" ".join(found))
    version_id = service.create_original(user_id, "", f"Built: {body.name}"[:120], builder.build(body))
    return {"version": service.get_version(user_id, version_id),
            **service.overview(user_id, version_id, "")}


@router.post("/suggestions", status_code=201, dependencies=[limit("ai")])
def create_suggestions(body: SuggestionsRequest, user_id: str = Depends(get_current_user)):
    preferences = body.model_dump(include={"target_role", "target_company", "summary_style", "extra_facts"})
    return service.create_session(user_id, body.version_id, body.mode, body.job_description.strip(),
                                  preferences, body.use_ai)


@router.post("/regenerate", dependencies=[limit("ai")])
def regenerate(body: RegenerateRequest, user_id: str = Depends(get_current_user)):
    return service.regenerate(user_id, body.session_id, body.suggestion_id, body.action,
                              body.user_facts, body.use_ai)


@router.post("/preview", dependencies=[limit("heavy")])
def preview(body: PreviewRequest, user_id: str = Depends(get_current_user)):
    return service.preview(user_id, body.session_id, [d.model_dump() for d in body.decisions])


@router.post("/apply", status_code=201, dependencies=[limit("heavy")])
def apply(body: ApplyRequest, user_id: str = Depends(get_current_user)):
    return service.apply(user_id, body.session_id, [d.model_dump() for d in body.decisions], body.version_name)


@router.post("/revert")
def revert(body: RevertRequest, user_id: str = Depends(get_current_user)):
    return service.parent_of(user_id, body.version_id)


@router.get("/versions")
def versions(user_id: str = Depends(get_current_user)):
    return service.list_versions(user_id)


@router.get("/versions/{version_id}")
def version(version_id: str, user_id: str = Depends(get_current_user)):
    return service.get_version(user_id, version_id)


@router.get("/versions/{version_id}/profile")
def version_profile(version_id: str, user_id: str = Depends(get_current_user)):
    return career.profile(user_id, version_id)


@router.delete("/versions/{version_id}")
def delete_version(version_id: str, user_id: str = Depends(get_current_user)):
    return {"deleted": service.delete_version(user_id, version_id)}


@router.delete("/data")
def delete_data(user_id: str = Depends(get_current_user)):
    return {"deleted": service.delete_all(user_id)}


@router.get("/compare")
def compare(base: str = Query(max_length=64), other: str = Query(max_length=64),
            user_id: str = Depends(get_current_user)):
    return service.compare_versions(user_id, base, other)


@router.get("/blank-template", dependencies=[limit("heavy")])
def blank_template(format: Literal["pdf", "docx"] = "pdf",
                   template: Literal["classic", "compact", "minimal", "modern"] = "classic",
                   user_id: str = Depends(get_current_user)):
    document = blank_template_module.BLANK
    if format == "pdf":
        data, media = export.to_pdf(document, template), "application/pdf"
    else:
        data = export.to_docx(document, template)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f"attachment; filename=resume_template.{format}"})


@router.get("/versions/{version_id}/export", dependencies=[limit("heavy")])
def export_version(version_id: str, format: Literal["pdf", "docx"] = "pdf",
                   template: Literal["classic", "compact", "minimal", "modern"] = "classic",
                   user_id: str = Depends(get_current_user)):
    _, document = service.document_of(user_id, version_id)
    if format == "pdf":
        data, media = export.to_pdf(document, template), "application/pdf"
    else:
        data = export.to_docx(document, template)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Response(data, media_type=media,
                    headers={"Content-Disposition": f"attachment; filename=resume.{format}"})
