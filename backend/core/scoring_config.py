"""
Central ATS scoring configuration — the only place weights and thresholds live.

Two scores are produced from one aggregation rule (weighted mean of the
available components):

* ``general``   — ATS compatibility of the resume on its own. Never changes
                  when a job description is supplied.
* ``job_match`` — fit against one job description.

Weights can be overridden with JSON in ``ATS_GENERAL_WEIGHTS`` /
``ATS_JOB_MATCH_WEIGHTS``, e.g. ``{"skill_evidence": 0.3}``. Weights are
validated and normalised to sum to 1.
"""
import json
import math
import os
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

SCORING_VERSION = "2.0"

DEFAULT_GENERAL_WEIGHTS: Dict[str, float] = {
    "formatting_structure": 0.20,
    "ats_parseability": 0.20,
    "content_quality": 0.15,
    "achievement_quality": 0.15,
    "skill_evidence": 0.20,
    "contact_completeness": 0.10,
}

DEFAULT_JOB_MATCH_WEIGHTS: Dict[str, float] = {
    "skill_relevance": 0.55,
    "keyword_relevance": 0.20,
    "experience_relevance": 0.25,
}

# (minimum score, band id, description). Heuristic bands chosen for this tool;
# they are not calibrated against any employer's applicant tracking system.
SCORE_BANDS: Tuple[Tuple[float, str, str], ...] = (
    (85, "strong", "Strong: most checks passed; only minor refinements suggested."),
    (70, "good", "Good: solid base with a few clear improvements available."),
    (50, "needs_work", "Needs work: several checks lost points; see the deductions."),
    (0, "major_gaps", "Major gaps: important content or structure is missing."),
)

SCORE_DISCLAIMER = (
    "This is a heuristic estimate from this tool's documented checks. It does not "
    "predict how any proprietary ATS will treat your resume and does not "
    "guarantee an interview."
)


def score_band(score: float) -> Tuple[str, str]:
    for minimum, band, description in SCORE_BANDS:
        if score >= minimum:
            return band, description
    return SCORE_BANDS[-1][1], SCORE_BANDS[-1][2]


def resolve_weights(defaults: Dict[str, float], overrides: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """Merge overrides into defaults, validate, and normalise to sum to 1."""
    merged = dict(defaults)
    for key, value in (overrides or {}).items():
        if key not in defaults:
            raise ValueError(f"Unknown scoring component: {key!r}")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Weight for {key!r} must be a finite number >= 0")
        merged[key] = float(value)
    total = sum(merged.values())
    if total <= 0:
        raise ValueError("At least one scoring weight must be greater than 0")
    return {key: value / total for key, value in merged.items()}


def _env_weights(name: str, defaults: Dict[str, float]) -> Dict[str, float]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return resolve_weights(defaults)
    overrides = json.loads(raw)
    if not isinstance(overrides, dict):
        raise ValueError(f"{name} must be a JSON object")
    return resolve_weights(defaults, overrides)


@dataclass(frozen=True)
class ScoringThresholds:
    # parseability
    min_words: int = 150
    table_char_limit: int = 10
    table_char_deduction: float = 15.0
    garbled_deduction: float = 25.0
    # formatting
    min_bullets: int = 3
    # content quality (shares of the component, sum to 100)
    action_verb_points: float = 60.0
    plain_voice_points: float = 20.0
    length_points: float = 20.0
    bullet_min_words: int = 6
    bullet_max_words: int = 35
    # achievements: share of statements with a number needed for full marks
    quantified_target_share: float = 0.5
    # job match
    preferred_skill_weight: float = 0.5
    max_jd_keywords: int = 15


@dataclass(frozen=True)
class ATSScoringConfig:
    general_weights: Dict[str, float] = field(
        default_factory=lambda: _env_weights("ATS_GENERAL_WEIGHTS", DEFAULT_GENERAL_WEIGHTS))
    job_match_weights: Dict[str, float] = field(
        default_factory=lambda: _env_weights("ATS_JOB_MATCH_WEIGHTS", DEFAULT_JOB_MATCH_WEIGHTS))
    thresholds: ScoringThresholds = field(default_factory=ScoringThresholds)

    def __post_init__(self):
        object.__setattr__(self, "general_weights",
                           resolve_weights(DEFAULT_GENERAL_WEIGHTS, self.general_weights))
        object.__setattr__(self, "job_match_weights",
                           resolve_weights(DEFAULT_JOB_MATCH_WEIGHTS, self.job_match_weights))


DEFAULT_SCORING_CONFIG = ATSScoringConfig()
