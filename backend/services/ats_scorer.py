import re
from typing import Dict, List, Optional, Tuple
import numpy as np

try:
    import spacy
except ImportError:
    spacy = None

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    SentenceTransformer = None

from backend.utils.file_utils import log_warning
from backend.core.config import SENTENCE_TRANSFORMER_MODEL
from backend.core.scoring_config import DEFAULT_SCORING_CONFIG, ATSScoringConfig
from backend.services.scoring_engine import BULLET_RE, _formatting_structure, score_resume
from backend.services.skill_taxonomy import normalize_skill_name

# A postal code only counts next to a place name/state or a PIN/ZIP label, so that
# phone numbers and quantities ("50000 users") are not read as addresses.
ZIP_CODE_PATTERN = (
    r'(?:,[ \t]*(?:[A-Z]{2}|[A-Z][a-z]+)[ \t]*[-–]?[ \t]*|\b(?i:pin|zip)(?:[ \t]*(?i:code))?[ \t:\-]*)'
    r'(?:\d{6}|\d{5}(?:-\d{4})?)(?![ \t\-]?\d)(?![ \t]+[a-z])'
    r'|\b[A-Z][a-z]+[ \t]*[-–][ \t]*\d{6}\b'     # "Bengaluru - 560001"
)

STREET_ADDRESS_PATTERN = (
    r'\b\d+\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+'
    r'(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Circle|Cir|Way|Place|Pl)\b'
)

def _tier_score(n: float, tiers: list) -> float:
    for threshold, pts in tiers:
        if n >= threshold:
            return pts
    return 0.0

# Location/privacy detection
def detect_location_info(text: str, nlp: Optional[object] = None) -> Dict:
    locations = []

    # method 01: spacy NER (if nlp available)
    if nlp is not None:
        try:
            doc = nlp(text)
            for ent in doc.ents:
                if ent.label_ in ['GPE', 'LOC']:
                    locations.append({'text': ent.text, 'type': ent.label_.lower(), 'start': ent.start_char})
        except Exception:
            pass

    #moetod02: street address regx
    for match in re.finditer(STREET_ADDRESS_PATTERN, text):
        locations.append({'text': match.group(), 'type': 'address', 'start': match.start()})

    #method03: ZIP/PIN CODE REGEX PATTERN
    for match in re.finditer(ZIP_CODE_PATTERN, text):
        locations.append({'text': match.group(), 'type': 'zip', 'start': match.start()})

    has_address = any(loc['type'] == 'address' for loc in locations)
    has_zip     = any(loc['type'] == 'zip'     for loc in locations)

    if has_address and has_zip:
        privacy_risk, penalty = 'high', 5.0
    elif has_address or has_zip:
        privacy_risk, penalty = 'high', 4.0
    elif len(locations) > 3:
        privacy_risk, penalty = 'medium', 3.0
    elif locations:
        privacy_risk, penalty = 'low', 2.0
    else:
        privacy_risk, penalty = 'none', 0.0

    recommendations = []
    if not locations:
        recommendations.append(" No privacy concerns detected.")
    if has_address:
        recommendations.append(" Remove full street addresses — ATS systems don't need this and it's a privacy risk.")
    if has_zip:
        recommendations.append(" Remove zip codes — this level of location detail is unnecessary.")
    if privacy_risk in ('low', 'medium') and not has_address and not has_zip:
        recommendations.append(" Consider reducing location mentions. 'City, State' in the contact header is sufficient.")

    return {
        'location_found':     len(locations) > 0,
        'detected_locations': locations,
        'privacy_risk':       privacy_risk,
        'recommendations':    recommendations,
        'penalty_applied':    penalty,
    }

def _calculate_semantic_similarity(skill: str, text: str, embedder: Optional[object] = None) -> float:
    # similarity = (A · B) / (|A| × |B|)
    if not skill or not text or embedder is None:
        return 0.0
    try:
        skill_vec  = embedder.encode(skill, convert_to_tensor=False)
        text_vec   = embedder.encode(text,  convert_to_tensor=False)

        similarity = np.dot(skill_vec, text_vec) / (
            np.linalg.norm(skill_vec) * np.linalg.norm(text_vec)
        )

        return float(max(0.0, min(1.0, similarity)))
    except Exception as e:
        log_warning(f"Similarity error for '{skill}': {e}", context='ats_scorer')
        return 0.0

def _skill_matches(skill: str, text: str, embedder: Optional[object] = None, threshold: float = 0.6) -> Tuple[bool, float]:
    # fast, direct check if skill is a substring of the text (case-insensitive)
    if not skill or not text:
        return False, 0.0
    if skill.lower() in text.lower():
        return True, 1.0
    
    if embedder is None:
        return False, 0.0

    # semantic similarity check using sentence embeddings
    sim = _calculate_semantic_similarity(skill, text, embedder)
    return sim >= threshold, sim

from backend.services.skill_validator import validate_skills_and_evidence


# Skill validation
def validate_skills_with_projects(
    skills: List[str],
    projects: List[Dict],
    experience_entries: List[Dict],
    embedder: Optional[object] = None,
    threshold: float = 0.6,
    config: ATSScoringConfig = DEFAULT_SCORING_CONFIG,
    detected_sections: Optional[object] = None,
) -> Dict:
    max_val_score = 15.0

    if not skills:
        return {
            'validated_skills':      [],
            'unvalidated_skills':    [],
            'validation_percentage': 0.0,
            'skill_project_mapping': {},
            'validation_score':      0.0,
            'skill_records':         [],
            'category_counts':       {},
            'status_counts':         {},
            'warnings':              ["No skills provided for validation."],
        }

    # Extract structured sections if available
    structured_sections: Dict[str, str] = {}
    header_text = ""
    if detected_sections is not None:
        if hasattr(detected_sections, 'sections'):
            structured_sections = dict(detected_sections.sections)
        elif isinstance(detected_sections, dict):
            structured_sections = dict(detected_sections)
        if hasattr(detected_sections, 'header'):
            header_text = detected_sections.header

    # Build fallback section texts if sections not already populated
    if 'experience' not in structured_sections and experience_entries:
        structured_sections['experience'] = '\n'.join(
            f"{e.get('job_title', '')} {e.get('company', '')} {e.get('description', '')}"
            for e in experience_entries
            if isinstance(e, dict)
        ).strip()

    if 'projects' not in structured_sections and projects:
        structured_sections['projects'] = '\n'.join(
            f"{p.get('title', '')} {p.get('description', '')}"
            for p in projects
            if isinstance(p, dict)
        ).strip()

    if 'skills' not in structured_sections and skills:
        structured_sections['skills'] = ', '.join(skills)

    # Use multi-domain evidence validation
    evidence_res = validate_skills_and_evidence(
        skills_list=skills,
        structured_sections=structured_sections,
        projects=projects,
        experience_entries=experience_entries,
        header_text=header_text,
    )

    validated_skills = list(evidence_res['validated_skills'])
    unvalidated_skills = list(evidence_res['unvalidated_skills'])
    skill_project_mapping = dict(evidence_res['skill_project_mapping'])

    # Vectorized batch semantic matching for remaining unvalidated skills if embedder is provided
    targets: List[Tuple[str, str]] = []
    for p in projects:
        t_text = f"{p.get('title', '')} {p.get('description', '')}".strip()
        if t_text:
            targets.append((p.get('title', 'Untitled Project'), t_text))
    exp_text = structured_sections.get('experience', '')
    if exp_text:
        targets.append(('Experience Section', exp_text))

    if unvalidated_skills and targets and embedder is not None:
        try:
            skill_vecs = embedder.encode(unvalidated_skills, convert_to_tensor=False)
            target_vecs = embedder.encode([t[1][:1000] for t in targets], convert_to_tensor=False)

            skill_norms = np.linalg.norm(skill_vecs, axis=1, keepdims=True)
            target_norms = np.linalg.norm(target_vecs, axis=1, keepdims=True)
            skill_norms[skill_norms == 0] = 1e-9
            target_norms[target_norms == 0] = 1e-9

            sim_matrix = np.dot(skill_vecs / skill_norms, (target_vecs / target_norms).T)

            remaining_unvalidated = []
            for i, skill in enumerate(unvalidated_skills):
                matched_targets = []
                max_sim = 0.0
                for j, (name, _) in enumerate(targets):
                    sim = float(sim_matrix[i, j])
                    if sim >= threshold:
                        matched_targets.append(name)
                        max_sim = max(max_sim, sim)

                if matched_targets:
                    validated_skills.append({
                        'skill': skill,
                        'projects': matched_targets,
                        'similarity': max_sim,
                    })
                    skill_project_mapping[skill] = matched_targets
                else:
                    remaining_unvalidated.append(skill)
            unvalidated_skills = remaining_unvalidated
        except Exception as e:
            log_warning(f"Batch embedding validation fallback: {e}", context='ats_scorer')

    total_count = len(skills)
    validation_percentage = len(validated_skills) / total_count if total_count > 0 else 0.0
    validation_score = min(max_val_score, round(validation_percentage * max_val_score, 2))

    return {
        'validated_skills':      validated_skills,
        'unvalidated_skills':    unvalidated_skills,
        'validation_percentage': validation_percentage,
        'skill_project_mapping': skill_project_mapping,
        'validation_score':      validation_score,
        'skill_records':         evidence_res.get('skill_records', []),
        'category_counts':       evidence_res.get('category_counts', {}),
        'status_counts':         evidence_res.get('status_counts', {}),
        'warnings':              evidence_res.get('warnings', []),
    }

# ── Scoring ─────────────────────────────────────────────────────
# All formulas live in backend/services/scoring_engine.py. The functions below
# adapt its output to the older call signatures and component scales.

LEGACY_MAX = {'formatting': 20.0, 'keywords': 25.0, 'content': 25.0,
              'skill_validation': 15.0, 'ats_compatibility': 15.0}


def _calc_formatting_score(parsed_resume: Dict, text: str) -> float:
    """Formatting component of the engine, on the legacy 0-20 scale."""
    present = {
        'experience': parsed_resume.get('experience'), 'education': parsed_resume.get('education'),
        'skills': parsed_resume.get('skills'), 'summary': parsed_resume.get('professional_summary'),
        'projects': parsed_resume.get('projects'),
    }
    sections = {k: 'present' for k, v in present.items() if v}
    bullets = [(line, True) for line in text.split('\n') if BULLET_RE.match(line)]
    score = _formatting_structure(sections, bullets, DEFAULT_SCORING_CONFIG)['score']
    return round(score / 100.0 * LEGACY_MAX['formatting'], 1)


def calculate_overall_score(
    text: str,
    parsed_resume: Optional[Dict] = None,
    skills: Optional[List[str]] = None,
    keywords: Optional[List[str]] = None,
    action_verbs: Optional[List[str]] = None,
    skill_validation_results: Optional[Dict] = None,
    grammar_results: Optional[Dict] = None,
    location_results: Optional[Dict] = None,
    jd_keywords: Optional[List[str]] = None,
    experience_months: int = 0,
    config: ATSScoringConfig = DEFAULT_SCORING_CONFIG,
    jd_text: Optional[str] = None,
    detected_sections: Optional[object] = None,
) -> Dict:
    """Score a resume. Only the text, sections, skill evidence and JD affect the result."""
    if not jd_text and jd_keywords:
        jd_text = ', '.join(jd_keywords)
    result = score_resume(
        text=text,
        skill_validation=skill_validation_results or {},
        jd_text=jd_text,
        detected_sections=detected_sections,
        config=config,
    )
    by_name = {c['component']: c['score'] or 0.0 for c in result['components']}

    def legacy(key: str, percent: float) -> float:
        return round(percent / 100.0 * LEGACY_MAX[key], 1)

    job = result['job_match']
    result.update({
        'formatting_score':        legacy('formatting', by_name['formatting_structure']),
        'keywords_score':          (legacy('keywords', job['score'])
                                    if job and job['score'] is not None else None),
        'content_score':           legacy('content', (by_name['content_quality']
                                                      + by_name['achievement_quality']) / 2),
        'skill_validation_score':  legacy('skill_validation', by_name['skill_evidence']),
        'ats_compatibility_score': legacy('ats_compatibility', by_name['ats_parseability']),
        'overall_interpretation':  result['interpretation'],
        'penalties': {},
        'bonuses':   {},
    })
    return result


#Overall score calculation and interpretation
def generate_strengths(
    score_results: Dict,
    skill_validation_results: Dict,
    grammar_results: Dict,
) -> List[str]:

    strengths = []

    if score_results['formatting_score']       >= 16:
        strengths.append(' Well-structured with clear sections and bullet points')
    if (score_results['keywords_score'] or 0)    >= 20:
        strengths.append(' Strong keyword optimization and skills presence')
    if score_results['content_score']           >= 20:
        strengths.append(' Excellent use of action verbs and quantifiable achievements')
    if score_results['skill_validation_score']  >= 12:
        pct = skill_validation_results.get('validation_percentage', 0) * 100
        strengths.append(f' {pct:.0f}% of skills are validated by projects')
    if score_results['ats_compatibility_score'] >= 13:
        strengths.append(' Excellent ATS compatibility with clean formatting')
    if grammar_results.get('checked', False) and grammar_results.get('total_errors', 0) == 0:
        strengths.append(' Error-free grammar and spelling')

    if not strengths:
        strengths.append('Your resume has potential - focus on the recommendations below')
    return strengths


#Critical issues that could cause ATS rejection
def generate_critical_issues(
    score_results: Dict,
    grammar_results: Dict,
    location_results: Dict,
) -> List[str]:
    issues = []

    critical_errors = len(grammar_results.get('critical_errors', []))
    if critical_errors > 0:
        issues.append(f' {critical_errors} critical grammar/spelling error(s) detected')
    if location_results.get('privacy_risk') == 'high':
        issues.append('High privacy risk: Remove detailed location information')
    if score_results['formatting_score']       < 10:
        issues.append(' Poor formatting: Add clear sections and bullet points')
    if score_results['keywords_score'] is not None and score_results['keywords_score'] < 12:
        issues.append(' Insufficient keywords and skills')
    if score_results['skill_validation_score'] < 7:
        issues.append(' Most skills lack supporting evidence in projects')

    return issues


#Actionable improvements to enhance ATS performance
def generate_improvements(
    score_results: Dict,
    skill_validation_results: Dict,
) -> List[str]:
    improvements = []

    if 12 <= score_results['formatting_score']       < 16:
        improvements.append('Add more bullet points and improve section organization')
    if 14 <= (score_results['keywords_score'] or 0)    < 20:
        improvements.append('Include more relevant keywords and technical skills')
    if 14 <= score_results['content_score']           < 20:
        improvements.append('Add more quantifiable achievements and action verbs')
    if 7  <= score_results['skill_validation_score']  < 12:
        unvalidated_count = len(skill_validation_results.get('unvalidated_skills', []))
        improvements.append(f'Validate {unvalidated_count} skill(s) by adding relevant project details')
    if 9  <= score_results['ats_compatibility_score'] < 13:
        improvements.append('Simplify formatting for better ATS compatibility')

    return improvements
