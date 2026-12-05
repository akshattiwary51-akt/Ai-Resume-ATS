from typing import Any, Dict, List, Optional
from pydantic import BaseModel

class ComponentScores(BaseModel):
    formatting: float
    keywords: Optional[float] = None   # job match only; null without a job description
    content: float
    skill_validation: float
    ats_compatibility: float

class JDComparison(BaseModel):
    match_percentage: Optional[float] = None   # null when it cannot be assessed
    semantic_similarity: float
    matched_keywords: List[str]
    missing_keywords: List[str]
    skills_gap: List[str]

class SkillValidationDetails(BaseModel):
    validated: List[Dict[str, Any]] = []       # [{'skill': str, 'projects': [str]}]
    unvalidated: List[str] = []                # ['Flask', 'A/B Testing', ...]
    total: int = 0
    validated_count: int = 0
    validation_pct: float = 0.0
    skill_records: List[Dict[str, Any]] = []
    category_counts: Dict[str, int] = {}
    status_counts: Dict[str, int] = {}
    warnings: List[str] = []

class IssueDetail(BaseModel):
    issue_title: str
    severity_level: str
    ats_impact: str
    explanation: str
    where_it_appears: str
    how_to_fix: str
    action_items: List[str] = []
    example_improvement: str

class ScoreComponent(BaseModel):
    component: str
    label: str
    score: Optional[float] = None
    max_score: int = 100
    weight: float = 0.0              # configured weight
    effective_weight: float = 0.0    # after excluding unavailable components
    contribution: float = 0.0
    status: str                      # 'available' | 'unavailable'
    evidence: List[str] = []
    deductions: List[str] = []
    suggestions: List[str] = []


class JobMatch(BaseModel):
    score: Optional[float] = None
    score_band: Optional[str] = None
    unavailable_reason: Optional[str] = None
    weight_coverage: float = 0.0
    components: List[ScoreComponent] = []
    requirements: Dict[str, Any] = {}
    matched_skills: List[str] = []
    missing_skills: List[str] = []
    matched_keywords: List[str] = []
    missing_keywords: List[str] = []


class AnalysisResponse(BaseModel):
    ATS_score: float
    component_scores: ComponentScores
    issues_summary: List[str]
    detailed_feedback: List[IssueDetail]
    jd_match_analysis: Optional[JDComparison] = None
    skill_validation_details: Optional[SkillValidationDetails] = None

    ats_score: float
    keyword_match: Optional[float] = None
    scoring_version: str = "1.0"
    score_band: str = ""
    score_breakdown: List[ScoreComponent] = []
    job_match: Optional[JobMatch] = None
    weight_coverage: float = 0.0
    disclaimer: str = ""
    not_assessed: List[str] = []
    privacy_warnings: List[str] = []
    missing_keywords: List[str] = []
    matched_keywords: List[str] = []
    suggestions: List[str] = []
    strengths: List[str] = []
    critical_issues: List[str] = []
    skills: List[str] = []
    jd_comparison: Optional[JDComparison] = None
    warnings: List[str] = []
    interpretation: str = ""
    recommendations: List[Dict[str, Any]] = []
    recommendations_summary: str = ""


class RewriteBulletRequest(BaseModel):
    bullet: str
    target_role: Optional[str] = None
    target_skill: Optional[str] = None


class RewriteBulletResponse(BaseModel):
    original: str
    rewritten: str
    action_verb: str
    critique: str
    suggested_metrics: List[str] = []
    _source: str = "deterministic"


class CoverLetterRequest(BaseModel):
    candidate_name: str = "Candidate"
    skills: List[str] = []
    experience_highlights: List[str] = []
    job_title: str = "Software Engineer"
    company_name: str = "Target Company"
    job_description: Optional[str] = None


class CoverLetterResponse(BaseModel):
    cover_letter: str
    source: str = "deterministic"
    warnings: List[str] = []


class InterviewPrepRequest(BaseModel):
    skills: List[str] = []
    job_title: Optional[str] = None
    unvalidated_skills: List[str] = []


class InterviewPrepResponse(BaseModel):
    target_role: str
    technical_questions: List[Dict[str, Any]] = []
    behavioral_questions: List[Dict[str, Any]] = []
    unvalidated_skill_tips: List[str] = []

