"""
LLM-based resume and job description parsing.

Supports Groq as primary provider with a deterministic fallback parser
that uses regex + spaCy when no LLM API key is available.
"""
import os
import re
import json
import logging
from typing import Dict, List, Optional

from backend.services.section_detector import detect_sections, DetectedSections
from backend.services.scoring_engine import (
    ACTION_VERBS, BULLET_RE, STOPWORDS, join_wrapped_lines, parse_jd_requirements,
)
from backend.services.skill_taxonomy import extract_skills_from_text
from backend.utils.dates import DATE_RANGE_RE, range_to_interval

logger = logging.getLogger('ats_resume_scorer')

# ── LLM Client ──

GROQ_MODEL = os.getenv('GROQ_MODEL', 'llama-3.3-70b-versatile')

_client = None


def _get_client():
    """Lazy-init the Groq client. Returns None if no API key."""
    global _client
    if _client is not None:
        return _client
    api_key = os.getenv('GROQ_API_KEY', '')
    if not api_key:
        return None
    try:
        from groq import Groq
        _client = Groq(api_key=api_key)
        return _client
    except Exception as exc:
        logger.warning(f'Failed to initialize Groq client: {exc}')
        return None


# ── Prompts ──

RESUME_SYSTEM_PROMPT = (
    "You are a resume parser. Extract information from the resume "
    "and return ONLY a valid JSON object. No explanation, no markdown."
)

RESUME_USER_PROMPT = """Extract the following from this resume and return as JSON:
{{
  "name": "full name",
  "email": "email address",
  "phone": "phone number",
  "linkedin": "LinkedIn URL if present, otherwise null",
  "github": "GitHub URL if present, otherwise null",
  "professional_summary": "the full text of the Summary, Profile, About Me, Objective, or Professional Summary section at the top of the resume. Copy the ENTIRE paragraph exactly as written. If no such section exists, return an empty string.",
  "skills": ["list", "of", "skills"],
  "experience": [
    {{
      "job_title": "",
      "company": "",
      "start_date": "",
      "end_date": "",
      "duration_months": 0,
      "description": ""
    }}
  ],
  "education": [
    {{
      "degree": "",
      "institution": "",
      "year": ""
    }}
  ],
  "certifications": ["list of certifications"],
  "projects": [
    {{
      "title": "project name",
      "description": "what the project does and how it was built",
      "technologies": ["tech", "used"]
    }}
  ],
  "action_verbs": ["strong action verbs used in bullet points, e.g. developed, implemented, designed"],
  "keywords": ["important keywords and phrases from the resume for ATS matching"]
}}

Important instructions:
- For duration_months, calculate the number of months between start_date and end_date. If end_date is "Present" or "Current", calculate from start_date to now.
- For skills, extract ALL technical and soft skills mentioned anywhere in the resume.
- For action_verbs, find verbs that start bullet points or describe achievements.
- For keywords, extract noun phrases and technical terms relevant to ATS matching.
- Return ONLY valid JSON. No markdown code fences, no explanation.

Resume Text:
{raw_text}"""

JD_SYSTEM_PROMPT = (
    "You are a job description parser. Extract information and "
    "return ONLY a valid JSON object. No explanation, no markdown."
)

JD_USER_PROMPT = """Extract the following from this job description and return as JSON:
{{
  "job_title": "",
  "required_skills": ["list of must-have skills"],
  "preferred_skills": ["list of nice-to-have skills"],
  "experience_required": "",
  "education_required": "",
  "key_responsibilities": ["list of responsibilities"],
  "keywords": ["important keywords and phrases for ATS matching"]
}}

Important instructions:
- required_skills: skills explicitly stated as required or must-have.
- preferred_skills: skills stated as preferred, nice-to-have, or bonus.
- keywords: extract ALL important terms an ATS system would match against,
  including skills, technologies, certifications, and domain terms.
- Return ONLY valid JSON. No markdown code fences, no explanation.

Job Description Text:
{raw_text}"""


# ── LLM Call ──

def _call_groq(client, system_prompt: str, user_prompt: str) -> str:
    """Make a chat completion request to Groq."""
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': user_prompt},
        ],
        temperature=0.0,
        max_tokens=4096,
    )
    return response.choices[0].message.content.strip()


def _try_parse_json(text: str) -> Optional[dict]:
    """Attempt to parse JSON from LLM response, stripping markdown fences."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.index("\n") if "\n" in cleaned else len(cleaned)
        cleaned = cleaned[first_newline + 1:]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
        cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return None


# ── Deterministic Fallback Parser ──

# Section detection is now handled by backend.services.section_detector.
# The old _SECTION_PATTERNS dict and _detect_sections() are replaced by
# detect_sections() from that module for better heading normalisation.

# Contact info extraction patterns
_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+')
_PHONE_RE = re.compile(r'(?:\+?\d{1,3}[-.\s]?)?\(?\d{2,4}\)?[-.\s]?\d{3,4}[-.\s]?\d{3,4}')
_LINKEDIN_RE = re.compile(r'(?:https?://)?(?:www\.)?linkedin\.com/in/[\w-]+/?', re.IGNORECASE)
_GITHUB_RE = re.compile(r'(?:https?://)?(?:www\.)?github\.com/[\w-]+/?', re.IGNORECASE)

# Action verbs commonly found in resumes
_ACTION_VERBS = {
    'developed', 'built', 'designed', 'implemented', 'created', 'managed',
    'led', 'improved', 'optimized', 'deployed', 'automated', 'integrated',
    'established', 'maintained', 'reduced', 'increased', 'achieved',
    'delivered', 'analyzed', 'configured', 'migrated', 'architected',
    'collaborated', 'mentored', 'presented', 'published', 'launched',
    'streamlined', 'engineered', 'refactored', 'tested', 'debugged',
    'documented', 'coordinated', 'facilitated', 'spearheaded', 'pioneered',
    'orchestrated', 'transformed', 'revamped', 'standardized', 'consolidated',
}


def _detect_sections(text: str) -> Dict[str, str]:
    """Split resume text into named sections based on heading patterns.

    This is a thin wrapper kept for backward compatibility.
    Internally delegates to :func:`backend.services.section_detector.detect_sections`.
    """
    detected = detect_sections(text)
    # Return format expected by callers: canonical_name → body text.
    # Include 'header' for compatibility with existing code.
    result: Dict[str, str] = {}
    if detected.header:
        result['header'] = detected.header
    result.update(detected.sections)
    return result


def _extract_skills_deterministic(text: str) -> List[str]:
    """Skills found in the text, using the shared taxonomy (canonical names)."""
    return sorted({r['name'] for r in extract_skills_from_text(text)})


def _extract_action_verbs(text: str) -> List[str]:
    """Find action verbs used at the start of bullet points or sentences."""
    found = set()
    for line in text.split('\n'):
        stripped = line.strip().lstrip('•-*◦').strip()
        if not stripped:
            continue
        first_word = stripped.split()[0].lower().rstrip('ed').rstrip('s')
        # Check against known action verbs (with flexible matching)
        for verb in _ACTION_VERBS:
            if stripped.lower().startswith(verb):
                found.add(verb.capitalize())
                break
    return sorted(found)


def _extract_keywords(text: str) -> List[str]:
    """Skills plus capitalised phrases, never spanning lines."""
    keywords = set(_extract_skills_deterministic(text))
    for line in text.split('\n'):
        for match in re.finditer(r'\b[A-Z][a-zA-Z]*(?:[ \t]+[A-Z][a-zA-Z]*){0,3}\b', line):
            phrase = match.group()
            if 3 <= len(phrase) <= 40 and phrase.lower() not in STOPWORDS and phrase.split()[0].lower() not in ACTION_VERBS:
                keywords.add(phrase)
    return sorted(keywords)[:50]


def _split_entries(section: str) -> List[Dict]:
    """Group a section into entries: a heading line followed by its statements."""
    entries: List[Dict] = []
    for line in join_wrapped_lines(section):
        stripped = line.strip()
        if not stripped:
            continue
        bullet = bool(BULLET_RE.match(line))
        body = BULLET_RE.sub('', stripped).strip()
        first = body.split()[0].lower().strip('.,:') if body else ''
        dated = DATE_RANGE_RE.search(body)
        is_statement = bullet or (not dated and (first in ACTION_VERBS or body.endswith('.')))
        if is_statement and entries:
            entries[-1]['lines'].append(body)
        elif dated and entries and not entries[-1]['lines'] and not entries[-1]['dates']:
            entries[-1]['dates'] = dated
            entries[-1]['heading'] += ' | ' + DATE_RANGE_RE.sub('', body)
        else:
            entries.append({'heading': DATE_RANGE_RE.sub('', body), 'dates': dated,
                            'lines': [body] if is_statement else []})
    for entry in entries:
        entry['heading'] = re.sub(r'\(\s*\)', '', entry['heading']).strip(' ,|-–—')
    return entries


_ROLE_RE = re.compile(
    r'\b(?:engineer|developer|intern|analyst|manager|consultant|designer|lead|scientist|'
    r'architect|associate|officer|accountant|specialist|administrator|trainee)\b', re.IGNORECASE)


def _experience_entries(section: str) -> List[Dict]:
    result = []
    for entry in _split_entries(section):
        parts = [p.strip() for p in re.split(r'\s+at\s+|\s*[,|@–—]\s*|\s+-\s+', entry['heading']) if p.strip()]
        # Header order varies; a role word identifies the title when there is one.
        title = next((p for p in parts if _ROLE_RE.search(p)), parts[0] if parts else '')
        others = [p for p in parts if p != title]
        dates = entry['dates']
        interval = range_to_interval(dates.group(1), dates.group(2)) if dates else None
        result.append({
            'job_title': title,
            'company': others[0] if others else '',
            'start_date': dates.group(1) if dates else '',
            'end_date': dates.group(2) if dates else '',
            'duration_months': interval[1] - interval[0] if interval else 0,
            'description': '\n'.join(entry['lines']),
        })
    return result


def _project_entries(section: str) -> List[Dict]:
    return [{
        'title': entry['heading'],
        'description': '\n'.join(entry['lines']),
        'technologies': _extract_skills_deterministic(entry['heading'] + '\n' + '\n'.join(entry['lines'])),
    } for entry in _split_entries(section)]


def _education_entries(section: str) -> List[Dict]:
    result = []
    for line in section.split('\n'):
        body = BULLET_RE.sub('', line).strip()
        if not body:
            continue
        year = re.findall(r'(?:19|20)\d{2}', body)
        parts = [p.strip() for p in re.split(r'\s*[,|–—]\s*|\s+-\s+', body) if p.strip()]
        if re.search(r'b\.?\s?tech|b\.?\s?e\b|b\.?\s?sc|m\.?\s?tech|m\.?\s?sc|bachelor|master|ph\.?d|diploma|bca|mca|mba|degree',
                     body, re.IGNORECASE) or not result:
            result.append({'degree': parts[0] if parts else body,
                           'institution': parts[1] if len(parts) > 1 else '',
                           'year': year[-1] if year else ''})
    return result


def parse_resume_deterministic(raw_text: str) -> Dict:
    """
    Deterministic resume parser — no LLM required.
    Uses regex, section detection, and pattern matching.
    """
    detected = detect_sections(raw_text)
    sections = detected.sections

    # Contact info from header or full text
    header = detected.header or raw_text[:500]

    email_match = _EMAIL_RE.search(header) or _EMAIL_RE.search(raw_text[:1000])
    phone_match = _PHONE_RE.search(header) or _PHONE_RE.search(raw_text[:1000])
    linkedin_match = _LINKEDIN_RE.search(raw_text)
    github_match = _GITHUB_RE.search(raw_text)

    # Extract name (usually first non-empty line)
    name = ''
    for line in raw_text.split('\n'):
        stripped = line.strip()
        if stripped and not _EMAIL_RE.search(stripped) and not _PHONE_RE.search(stripped):
            if len(stripped) < 50 and not any(c.isdigit() for c in stripped[:5]):
                name = stripped
                break

    skills = _extract_skills_deterministic(raw_text)
    action_verbs = _extract_action_verbs(raw_text)
    keywords = _extract_keywords(raw_text)

    summary_text = sections.get('summary', '')

    result = {
        'name': name,
        'email': email_match.group() if email_match else None,
        'phone': phone_match.group() if phone_match else None,
        'linkedin': linkedin_match.group() if linkedin_match else None,
        'github': github_match.group() if github_match else None,
        'professional_summary': summary_text,
        'skills': skills,
        'experience': _experience_entries(sections.get('experience', '')),
        'education': _education_entries(sections.get('education', '')),
        'certifications': [BULLET_RE.sub('', l).strip()
                           for l in sections.get('certifications', '').split('\n') if l.strip()],
        'projects': _project_entries(sections.get('projects', '')),
        'action_verbs': action_verbs,
        'keywords': keywords,
        '_parsed_by': 'deterministic',
        '_detected_sections': detected,
    }

    return result


# ── Validation ──

def _validate_resume_result(result: Optional[dict]) -> dict:
    """Ensure all expected fields exist with correct types."""
    if result is None:
        result = {}

    defaults = {
        'name': '',
        'email': None,
        'phone': None,
        'linkedin': None,
        'github': None,
        'professional_summary': '',
        'skills': [],
        'experience': [],
        'education': [],
        'certifications': [],
        'projects': [],
        'action_verbs': [],
        'keywords': [],
    }
    for key, default in defaults.items():
        if key not in result or result[key] is None:
            result[key] = default
        # Ensure list fields are actually lists
        if isinstance(default, list) and not isinstance(result[key], list):
            result[key] = default

    # Validate experience entries
    for exp in result.get('experience', []):
        if not isinstance(exp, dict):
            continue
        exp.setdefault('job_title', '')
        exp.setdefault('company', '')
        exp.setdefault('start_date', '')
        exp.setdefault('end_date', '')
        exp.setdefault('duration_months', 0)
        exp.setdefault('description', '')
        try:
            exp['duration_months'] = int(exp['duration_months'])
        except (ValueError, TypeError):
            exp['duration_months'] = 0

    # Validate project entries
    for proj in result.get('projects', []):
        if not isinstance(proj, dict):
            continue
        proj.setdefault('title', '')
        proj.setdefault('description', '')
        proj.setdefault('technologies', [])

    return result


def _validate_jd_result(result: Optional[dict]) -> dict:
    """Ensure all expected JD fields exist with correct types."""
    if result is None:
        result = {}

    defaults = {
        'job_title': '',
        'required_skills': [],
        'preferred_skills': [],
        'experience_required': '',
        'education_required': '',
        'key_responsibilities': [],
        'keywords': [],
    }
    for key, default in defaults.items():
        if key not in result or result[key] is None:
            result[key] = default
        if isinstance(default, list) and not isinstance(result[key], list):
            result[key] = default

    return result


# ── Public API ──

def parse_resume(raw_text: str) -> Dict:
    """
    Parse a resume into structured JSON.

    Strategy:
    1. Try LLM parsing (Groq) if available
    2. Fall back to deterministic parsing if LLM unavailable or fails
    3. Merge: use deterministic extraction to fill gaps in LLM output

    Every code path attaches ``_detected_sections`` (a :class:`DetectedSections`
    object) so downstream code can reason about which sections the text
    actually contains — independent of how the LLM parsed fields.
    """
    # Always run deterministic section detection so that
    # missing-section recommendations are based on what the text
    # actually contains, not on whether the LLM populated a field.
    detected = detect_sections(raw_text)

    client = _get_client()

    # If no LLM available, use deterministic parser
    if client is None:
        logger.info('No LLM API key configured — using deterministic resume parser')
        result = parse_resume_deterministic(raw_text)
        result['_detected_sections'] = detected
        return _validate_resume_result(result)

    # Try LLM parsing
    try:
        prompt = RESUME_USER_PROMPT.format(raw_text=raw_text[:8000])
        raw_response = _call_groq(client, RESUME_SYSTEM_PROMPT, prompt)
        result = _try_parse_json(raw_response)

        # FIX: Original had inverted logic (if result is None → validate None)
        if result is not None:
            result['_parsed_by'] = 'llm'
            result['_detected_sections'] = detected
            return _validate_resume_result(result)

        # First attempt failed — retry with stricter prompt
        logger.warning('Groq resume parse: first attempt returned invalid JSON, retrying...')
        strict_prompt = (
            "Your previous response was not valid JSON. "
            "Return ONLY the raw JSON object, no markdown, no explanation, no code fences.\n\n"
            + prompt
        )
        raw_response = _call_groq(client, RESUME_SYSTEM_PROMPT, strict_prompt)
        result = _try_parse_json(raw_response)
        if result is not None:
            result['_parsed_by'] = 'llm_retry'
            result['_detected_sections'] = detected
            return _validate_resume_result(result)

        # LLM failed both attempts — fall back to deterministic
        logger.warning('Groq returned unparseable JSON after retry — falling back to deterministic parser')
        result = parse_resume_deterministic(raw_text)
        result['_parsed_by'] = 'deterministic_fallback'
        result['_detected_sections'] = detected
        return _validate_resume_result(result)

    except Exception as exc:
        logger.warning(f'LLM resume parsing failed: {exc} — falling back to deterministic parser')
        result = parse_resume_deterministic(raw_text)
        result['_parsed_by'] = 'deterministic_fallback'
        result['_detected_sections'] = detected
        return _validate_resume_result(result)


def parse_job_description(raw_text: str) -> Dict:
    """
    Parse a job description into structured JSON.
    Falls back to basic keyword extraction if LLM is unavailable.
    """
    client = _get_client()

    if client is None:
        logger.info('No LLM API key — using deterministic JD parser')
        return _parse_jd_deterministic(raw_text)

    try:
        prompt = JD_USER_PROMPT.format(raw_text=raw_text[:8000])
        raw_response = _call_groq(client, JD_SYSTEM_PROMPT, prompt)
        result = _try_parse_json(raw_response)
        if result is not None:
            return _validate_jd_result(result)

        logger.warning('Groq JD parse: first attempt returned invalid JSON, retrying...')
        strict_prompt = (
            "Your previous response was not valid JSON. "
            "Return ONLY the raw JSON object, no markdown, no explanation, no code fences.\n\n"
            + prompt
        )
        raw_response = _call_groq(client, JD_SYSTEM_PROMPT, strict_prompt)
        result = _try_parse_json(raw_response)
        if result is not None:
            return _validate_jd_result(result)

        logger.warning('Groq JD parse failed after retry — falling back to deterministic')
        return _parse_jd_deterministic(raw_text)

    except Exception as exc:
        logger.warning(f'LLM JD parsing failed: {exc} — falling back to deterministic parser')
        return _parse_jd_deterministic(raw_text)


def _parse_jd_deterministic(raw_text: str) -> Dict:
    """JD parsing without an LLM, using the same rules the scorer uses."""
    requirements = parse_jd_requirements(raw_text)
    return _validate_jd_result({
        'job_title': '',
        'required_skills': requirements['required_skills'],
        'preferred_skills': requirements['preferred_skills'],
        'experience_required': (f"{requirements['years_required']} years"
                                if requirements['years_required'] else ''),
        'education_required': '',
        'key_responsibilities': [],
        'keywords': requirements['required_skills'] + requirements['preferred_skills'] + requirements['keywords'],
        '_parsed_by': 'deterministic',
    })
