# pyrefly: ignore [missing-import]
import logging
from typing import Dict, List, Optional

try:
    import spacy
except ImportError:
    spacy = None

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

from backend.models.schemas import IssueDetail
from backend.services.groq_parser import parse_resume, parse_resume_deterministic
from backend.services.jd_matcher import calculate_semantic_similarity
from backend.utils.dates import total_months
from backend.services.feedback_engine import analyze_issues, generate_issues_summary
from backend.services.ats_scorer import calculate_overall_score, validate_skills_with_projects
from backend.services.section_detector import DetectedSections


def analyze_full_resume(
    resume_text: str,
    nlp: Optional[object] = None,
    embedder: Optional[object] = None,
    job_description: Optional[str] = None,
) -> Dict:
    logger = logging.getLogger('ats_resume_scorer')
    parsed_resume = parse_resume(resume_text)
    # Counts only: resume content must never reach the logs.
    logger.info('Parsed resume: %d skills, %d experience entries',
                len(parsed_resume.get('skills', [])), len(parsed_resume.get('experience', [])))

    skills          = parsed_resume.get('skills', [])
    projects        = parsed_resume.get('projects', [])
    keywords        = parsed_resume.get('keywords', [])
    action_verbs    = parsed_resume.get('action_verbs', [])

    detected_sections_obj = parsed_resume.get('_detected_sections')
    experience_text = detected_sections_obj.get_section('experience', '') if detected_sections_obj else ''
    experience_months = total_months(experience_text) or 0

    contact_info = {
        'email':     parsed_resume.get('email'),
        'phone':     parsed_resume.get('phone'),
        'linkedin':  parsed_resume.get('linkedin'),
        'github':    parsed_resume.get('github'),
        'portfolio': None,
    }
    skill_validation = validate_skills_with_projects(
        skills=skills,
        projects=projects,
        experience_entries=parsed_resume.get('experience', []),
        embedder=embedder,
        detected_sections=detected_sections_obj,
    )

    from backend.utils.file_utils import get_default_grammar_results
    from backend.services.ats_scorer import detect_location_info
    from backend.services.recommendation_engine import (
        generate_all_recommendations,
        format_recommendations_for_api,
        get_recommendation_summary,
    )

    grammar_results = get_default_grammar_results()
    try:
        location_results = detect_location_info(resume_text, nlp)
    except Exception as loc_err:
        from backend.utils.file_utils import get_default_location_results
        location_results = get_default_location_results()

    # Scores must not depend on the LLM, so they use their own deterministic
    # skill evidence. `skill_validation` above is what the user is shown.
    deterministic = parse_resume_deterministic(resume_text)
    scoring_validation = validate_skills_with_projects(
        skills=deterministic['skills'],
        projects=deterministic['projects'],
        experience_entries=deterministic['experience'],
        embedder=embedder,
        detected_sections=deterministic['_detected_sections'],
    )
    if parsed_resume.get('_parsed_by') != 'deterministic':
        skill_validation = scoring_validation

    scores = calculate_overall_score(
        text=resume_text,
        parsed_resume=parsed_resume,
        skills=skills,
        keywords=keywords,
        action_verbs=action_verbs,
        skill_validation_results=scoring_validation,
        grammar_results=grammar_results,
        location_results=location_results,
        experience_months=experience_months,
        jd_text=(job_description or '').strip() or None,
        detected_sections=detected_sections_obj,
    )

    # The job comparison is a view of the scoring engine's job match.
    job_match = scores['job_match']
    jd_comparison_result = None
    if job_match:
        jd_comparison_result = {
            'match_percentage':    job_match['score'],
            'semantic_similarity': calculate_semantic_similarity(resume_text, job_description, embedder),
            'matched_keywords':    job_match['matched_keywords'],
            'missing_keywords':    job_match['missing_keywords'],
            'skills_gap':          job_match['missing_skills'],
        }
    # Extract the detected sections object (always present after Phase 2)
    detected_sections: DetectedSections = parsed_resume.get('_detected_sections')  # type: ignore[assignment]

    detailed_feedback = analyze_issues(
        resume_text=resume_text,
        parsed_resume=parsed_resume,
        skills=skills,
        projects=projects,
        action_verbs=action_verbs,
        skill_validation=skill_validation,
        scores=scores,
        contact_info=contact_info,
        detected_sections=detected_sections,
    )

    issues_summary = generate_issues_summary(detailed_feedback)

    # Build sections dict for recommendations — prefer detected sections
    if detected_sections is not None:
        raw_sections = {
            'experience': detected_sections.get_section('experience', ''),
            'education': detected_sections.get_section('education', ''),
            'skills': detected_sections.get_section('skills', ''),
            'summary': detected_sections.get_section('summary', ''),
            'projects': detected_sections.get_section('projects', ''),
            'certifications': detected_sections.get_section('certifications', ''),
            'achievements': detected_sections.get_section('achievements', ''),
        }
    else:
        # Fallback to old behaviour when _detected_sections is missing
        raw_sections = {
            'experience': ' '.join(e.get('description', '') for e in parsed_resume.get('experience', []) if isinstance(e, dict)),
            'education': ' '.join(str(e) for e in parsed_resume.get('education', []) if isinstance(e, dict)),
            'skills': ' '.join(skills),
            'summary': parsed_resume.get('professional_summary', ''),
        }
    recs_result = generate_all_recommendations(
        skill_validation_results=skill_validation,
        grammar_results=grammar_results,
        location_results=location_results,
        score_results=scores,
        sections=raw_sections,
        resume_keywords=keywords,
        keyword_analysis=(jd_comparison_result
                          if jd_comparison_result and jd_comparison_result['match_percentage'] is not None
                          else None),
        detected_sections=detected_sections,
    )
    recommendations_list = format_recommendations_for_api(recs_result)
    recommendations_summary = get_recommendation_summary(recs_result)

    validated_raw   = skill_validation.get('validated_skills', [])
    unvalidated_raw = skill_validation.get('unvalidated_skills', [])
    total_skills    = len(validated_raw) + len(unvalidated_raw)
    val_pct         = round((len(validated_raw) / total_skills * 100) if total_skills > 0 else 0, 1)

    skill_validation_details = {
        "validated": [
            {
                "skill":    item['skill'],
                "projects": item.get('projects', []),
            }
            for item in validated_raw
        ],
        "unvalidated":     unvalidated_raw,
        "total":           total_skills,
        "validated_count": len(validated_raw),
        "validation_pct":  val_pct,
        "skill_records":   skill_validation.get('skill_records', []),
        "category_counts": skill_validation.get('category_counts', {}),
        "status_counts":   skill_validation.get('status_counts', {}),
        "warnings":        skill_validation.get('warnings', []),
    }

    return {
        "ATS_score":          scores['overall_score'],
        "ats_score":          scores['overall_score'],
        "scoring_version":   scores['scoring_version'],
        "score_band":        scores['score_band'],
        "score_breakdown":   scores['components'],
        "job_match":         job_match,
        "weight_coverage":   scores['weight_coverage'],
        "disclaimer":        scores['disclaimer'],
        "not_assessed":      scores['not_assessed'],
        "keyword_match":     (job_match or {}).get('score'),
        "privacy_warnings":  ([r.strip() for r in location_results.get('recommendations', [])]
                              if location_results.get('privacy_risk') == 'high' else []),
        "component_scores": {
            "formatting":       scores['formatting_score'],
            "keywords":         scores['keywords_score'],
            "content":          scores['content_score'],
            "skill_validation": scores['skill_validation_score'],
            "ats_compatibility": scores['ats_compatibility_score'],
        },
        "issues_summary":    issues_summary,
        "detailed_feedback": detailed_feedback,
        "jd_match_analysis": jd_comparison_result,
        "jd_comparison":     jd_comparison_result,
        "skills":            skills,
        "matched_keywords":  (
            jd_comparison_result['matched_keywords']
            if jd_comparison_result else list(keywords[:20])
        ),
        "missing_keywords":  (
            jd_comparison_result['missing_keywords']
            if jd_comparison_result else []
        ),
        "strengths": _generate_strengths(parsed_resume, skills, projects, action_verbs, skill_validation, scores),
        "interpretation":    scores.get('overall_interpretation', ''),
        "skill_validation_details": skill_validation_details,
        "experience_months": experience_months,
        "parsed_resume":     parsed_resume,
        "location_results":  location_results,
        "recommendations":   recommendations_list,
        "recommendations_summary": recommendations_summary,
    }


def _generate_strengths(
    parsed_resume: Dict, skills: List, projects: List,
    action_verbs: List, skill_validation: Dict, scores: Dict,
) -> List[str]:
    """Generate a list of things the resume does well, based on actual structured data."""
    strengths = []

    if parsed_resume.get('experience'):
        strengths.append("Has a dedicated Experience section")
    if parsed_resume.get('projects') or len(projects) > 0:
        strengths.append("Includes a Projects section showcasing applied skills")
    if parsed_resume.get('education'):
        strengths.append("Education section is present")
    if parsed_resume.get('skills'):
        strengths.append("Clear Skills section with listed technologies")
    if parsed_resume.get('professional_summary', '').strip():
        strengths.append("Professional Summary provides a quick overview")

    if len(skills) >= 8:
        strengths.append(f"Strong skill set — {len(skills)} skills detected")
    if len(action_verbs) >= 5:
        strengths.append(f"Uses {len(action_verbs)} strong action verbs in bullet points")

    validated = skill_validation.get('validated_skills', [])
    if len(validated) >= 3:
        strengths.append(f"{len(validated)} skills are backed by project/experience evidence")

    if scores.get('formatting_score', 0) >= 16:
        strengths.append("Well-formatted and ATS-friendly structure")
    if scores.get('content_score', 0) >= 20:
        strengths.append("Content quality is high with measurable achievements")

    return strengths
