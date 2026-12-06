import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile

from backend.api.auth import get_current_user
from backend.api.rate_limit import limit
from backend.core.config import MAX_FILE_SIZE_BYTES
from backend.models.schemas import (
    AnalysisResponse,
    ComponentScores,
    JDComparison,
    SkillValidationDetails,
    RewriteBulletRequest,
    RewriteBulletResponse,
    CoverLetterRequest,
    CoverLetterResponse,
    InterviewPrepRequest,
    InterviewPrepResponse,
)
from backend.utils.file_utils import (
    get_default_grammar_results,
    get_default_location_results,
    get_default_skill_validation_results,
)

logger = logging.getLogger('ats_resume_scorer')

router = APIRouter(prefix='/api/v1', tags=['Analysis'])

def _clean(text: str) -> str:
    for prefix in ('✅', '🌟', '❌', '⚠️', '📝', '🔴', '🟡', '🟢', '🟠', '👍'):
        text = text.lstrip(prefix)
    return text.strip()

@router.post('/analyze-resume', response_model=AnalysisResponse, dependencies=[limit('heavy')])
async def analyze_resume(
    request: Request,
    resume: UploadFile = File(..., description='Resume file — PDF or DOCX, max 5 MB'),
    job_description: str = Form('', max_length=20000, description='Job description text (optional)'),
    job_title: str = Form('', max_length=200, description='Target job title (optional)'),
    user_id: str = Depends(get_current_user),
):
    warnings: List[str] = []


    nlp      = request.app.state.nlp
    embedder = request.app.state.embedder


    try:
        filename   = resume.filename or 'resume'
        # Read at most one byte past the limit so oversized uploads are rejected
        # by validation without loading the whole file.
        file_bytes = await resume.read(MAX_FILE_SIZE_BYTES + 1)

        from backend.services.resume_parser import (
            FileParsingError,
            FileValidationError,
            parse_resume_file,
        )

        resume_text, _metadata = parse_resume_file(file_bytes, filename)
        logger.info('Parsed upload: %d chars extracted', len(resume_text))

    except FileValidationError as val_err:
        user_msg = getattr(val_err, 'user_message', str(val_err))
        logger.warning(f'File validation failed: {user_msg}')
        raise HTTPException(
            status_code=400,
            detail=user_msg,
        )
    except FileParsingError as parse_err:
        user_msg = getattr(parse_err, 'user_message', str(parse_err))
        logger.warning(f'File parsing failed: {user_msg}')
        raise HTTPException(
            status_code=422,
            detail=user_msg,
        )
    except Exception as exc:
        logger.error(f'File parsing failed: {exc}', exc_info=True)
        raise HTTPException(
            status_code=422,
            detail='Could not read or parse the resume. Please ensure it is a valid PDF, DOCX, or TXT file.',
        )

    #Full Analysis Pipeline 
    try:
        from backend.services.resume_analyzer import analyze_full_resume
        
        result = analyze_full_resume(
            resume_text=resume_text,
            nlp=nlp,
            embedder=embedder,
            job_description=job_description
        )
    except Exception as exc:
        logger.error(f'Full analysis pipeline failed: {type(exc).__name__}', exc_info=True)
        raise HTTPException(status_code=500, detail='Analysis failed. Please try again.')

    #Extract jd_comparison details
    jd_comparison_result = None
    if result.get('jd_comparison'):
        jd_comparison_result = JDComparison(
            match_percentage=result['jd_comparison'].get('match_percentage'),
            semantic_similarity=round(float(result['jd_comparison'].get('semantic_similarity', 0.0)), 3),
            matched_keywords=result['jd_comparison'].get('matched_keywords', [])[:20],
            missing_keywords=result['jd_comparison'].get('missing_keywords', [])[:15],
            skills_gap=result['jd_comparison'].get('skills_gap', [])[:10],
        )

    # Convert detailed_feedback objects from prediction into what schema expects
    detailed_fb = result.get('detailed_feedback', [])
    

    svd_raw = result.get('skill_validation_details') or {}
    skill_val_details = SkillValidationDetails(
        validated       = svd_raw.get('validated', []),
        unvalidated     = svd_raw.get('unvalidated', []),
        total           = svd_raw.get('total', 0),
        validated_count = svd_raw.get('validated_count', 0),
        validation_pct  = svd_raw.get('validation_pct', 0.0),
        skill_records   = svd_raw.get('skill_records', []),
        category_counts = svd_raw.get('category_counts', {}),
        status_counts   = svd_raw.get('status_counts', {}),
        warnings        = svd_raw.get('warnings', []),
    )

    response = AnalysisResponse(
        ATS_score=result['ats_score'],
        component_scores=ComponentScores(**result['component_scores']),
        issues_summary=result['issues_summary'],
        detailed_feedback=detailed_fb,
        jd_match_analysis=jd_comparison_result,
        skill_validation_details=skill_val_details,

        # Retro-compatibility fields
        ats_score=result['ats_score'],
        keyword_match=result.get('keyword_match'),
        scoring_version=result['scoring_version'],
        score_band=result['score_band'],
        score_breakdown=result['score_breakdown'],
        job_match=result['job_match'],
        weight_coverage=result['weight_coverage'],
        disclaimer=result['disclaimer'],
        not_assessed=result['not_assessed'],
        privacy_warnings=result['privacy_warnings'],
        missing_keywords=result.get('missing_keywords', []),
        matched_keywords=result.get('matched_keywords', []),
        skills=list(result.get('skills', [])[:20]),
        jd_comparison=jd_comparison_result,
        interpretation=result.get('interpretation', ''),
        strengths=result.get('strengths', []),
        recommendations=result.get('recommendations', []),
        recommendations_summary=result.get('recommendations_summary', ''),
    )


    try:
        from backend.database.supabase_db import save_analysis
        await save_analysis(user_id, filename, result, job_title=job_title.strip() or None)
    except Exception as exc:
        logger.warning(f'History save failed (non-blocking): {exc}')

    return response

@router.get('/health')
async def health_check(request: Request):
    """Health check — confirms models are loaded and the API is ready."""
    return {
        'status':          'healthy',
        'nlp_loaded':      request.app.state.nlp is not None,
        'embedder_loaded': request.app.state.embedder is not None,
    }

@router.get('/history')
async def get_history(
    limit_rows: int = Query(50, alias='limit', ge=1, le=100),
    offset: int = Query(0, ge=0),
    user_id: str = Depends(get_current_user),
):
    """Return the signed-in user's past analyses (identity comes from the JWT)."""
    from backend.database.supabase_db import HistoryError, get_user_history
    try:
        return await get_user_history(user_id, limit_rows, offset)
    except HistoryError:
        raise HTTPException(status_code=503, detail='History is unavailable right now.')


@router.delete('/history/{analysis_id}')
async def delete_history_entry(
    analysis_id: str,
    user_id: str = Depends(get_current_user),
):
    """Delete one analysis from the signed-in user's history."""
    from backend.database.supabase_db import HistoryError, delete_analysis
    try:
        success = await delete_analysis(analysis_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail='Analysis not found or not owned by this user.')
        return {'status': 'deleted', 'id': analysis_id}
    except HTTPException:
        raise
    except HistoryError:
        raise HTTPException(status_code=503, detail='History is unavailable right now.')
    except Exception as exc:
        logger.error(f'History delete failed: {exc}')
        raise HTTPException(status_code=500, detail='Could not delete the analysis.')
    

@router.post('/generate-pdf', dependencies=[limit('heavy')])
async def generate_pdf(
    data: AnalysisResponse,
    user_id: str = Depends(get_current_user),
):
    from backend.services.report_generator import generate_html_reports
    from backend.services.pdf_export import generate_combined_pdf
    from fastapi.responses import Response

    try:
        html_docs = generate_html_reports(data.model_dump())
        pdf_bytes = generate_combined_pdf(html_docs)
    except Exception:
        logger.exception('PDF report generation failed')
        raise HTTPException(status_code=500, detail='Could not generate the PDF report.')

    return Response(
        content=pdf_bytes,
        media_type='application/pdf',
        headers={'Content-Disposition': 'attachment; filename=ats_report.pdf'},
    )

@router.get('/history/{analysis_id}/pdf', dependencies=[limit('heavy')])
async def generate_history_pdf(
    analysis_id: str,
    user_id: str = Depends(get_current_user),
):
    from backend.database.supabase_db import HistoryError, get_analysis
    from backend.services.report_generator import generate_html_reports
    from backend.services.pdf_export import generate_combined_pdf
    from fastapi.responses import Response

    try:
        entry = await get_analysis(analysis_id, user_id)
    except HistoryError:
        raise HTTPException(status_code=503, detail='History is unavailable right now.')
    analysis_data = entry["analysis_result"] if entry else None

    if not analysis_data:
        raise HTTPException(status_code=404, detail="Analysis not found")

    try:
        html_docs = generate_html_reports(analysis_data)
        pdf_bytes = generate_combined_pdf(html_docs)

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=ats_report_{analysis_id}.pdf"
            }
        )
    except Exception as e:
        logger.error(f'Failed to generate PDF for history: {e}')
        raise HTTPException(status_code=500, detail='Could not generate the PDF report.')


@router.post('/rewrite-bullet', dependencies=[limit('ai')], response_model=RewriteBulletResponse, tags=['AI Enhancement'])
async def rewrite_bullet_endpoint(
    payload: RewriteBulletRequest,
    user_id: str = Depends(get_current_user),
):
    """Rewrite a resume bullet point into an impactful, metrics-driven statement."""
    from backend.services.ai_enhancer import rewrite_bullet_point
    try:
        return rewrite_bullet_point(
            bullet=payload.bullet,
            target_role=payload.target_role,
            target_skill=payload.target_skill,
        )
    except Exception as exc:
        logger.error(f"Bullet rewrite failed: {exc}")
        raise HTTPException(status_code=500, detail='Could not rewrite the bullet.')


@router.post('/generate-cover-letter', dependencies=[limit('ai')], response_model=CoverLetterResponse, tags=['AI Enhancement'])
async def cover_letter_endpoint(
    payload: CoverLetterRequest,
    user_id: str = Depends(get_current_user),
):
    """Generate a targeted, high-impact cover letter tailored to candidate background and role."""
    from backend.services.ai_enhancer import generate_cover_letter
    try:
        return generate_cover_letter(
            candidate_name=payload.candidate_name,
            skills=payload.skills,
            experience_highlights=payload.experience_highlights,
            job_title=payload.job_title,
            company_name=payload.company_name,
            job_description=payload.job_description,
        )
    except Exception as exc:
        logger.error(f"Cover letter generation failed: {exc}")
        raise HTTPException(status_code=500, detail='Could not generate the cover letter.')


@router.post('/interview-prep', dependencies=[limit('ai')], response_model=InterviewPrepResponse, tags=['AI Enhancement'])
async def interview_prep_endpoint(
    payload: InterviewPrepRequest,
    user_id: str = Depends(get_current_user),
):
    """Generate technical and behavioral interview preparation questions."""
    from backend.services.ai_enhancer import generate_interview_prep
    try:
        return generate_interview_prep(
            skills=payload.skills,
            job_title=payload.job_title,
            unvalidated_skills=payload.unvalidated_skills,
        )
    except Exception as exc:
        logger.error(f"Interview prep generation failed: {exc}")
        raise HTTPException(status_code=500, detail='Could not generate interview preparation.')


@router.get('/skill-taxonomy', tags=['Taxonomy'])
async def get_skill_taxonomy():
    """Retrieve recognized canonical technical skills and domains."""
    from backend.services.skill_taxonomy import SKILL_TAXONOMY
    return {
        "total_skills": len(SKILL_TAXONOMY),
        "skills": [
            {
                "canonical": data["canonical"],
                "category": data["category"],
                "aliases": data["aliases"],
            }
            for data in SKILL_TAXONOMY.values()
        ],
    }