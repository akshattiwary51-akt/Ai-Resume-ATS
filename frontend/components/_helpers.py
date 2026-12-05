from typing import Tuple

_BAND_STYLE = {
    "strong":     ("#2e7d32", "#e8f5e9", "🌟"),
    "good":       ("#2e7d32", "#e8f5e9", "✅"),
    "needs_work": ("#b45309", "#fff3e0", "⚠️"),
    "major_gaps": ("#c62828", "#ffebee", "🔴"),
}


def _band_for(score: float) -> str:
    """Fallback for old saved analyses that carry no band."""
    if score >= 85:
        return "strong"
    if score >= 70:
        return "good"
    return "needs_work" if score >= 50 else "major_gaps"


def get_score_color(score: float, band: str = "") -> Tuple[str, str]:
    """Return (text_color, background_color) for a score band."""
    style = _BAND_STYLE.get(band) or _BAND_STYLE[_band_for(score)]
    return style[0], style[1]


def get_score_emoji(score: float, band: str = "") -> str:
    return (_BAND_STYLE.get(band) or _BAND_STYLE[_band_for(score)])[2]


def get_severity_style(severity: str) -> Tuple[str, str, str]:
    """
    Return (icon, text_color, background_color) for an IssueDetail severity.
    Matches the values the backend emits in `detailed_feedback[].severity_level`.
    """
    level = (severity or "").lower()
    if level in ("critical", "high"):
        return "🔴", "#c62828", "#ffebee"
    if level == "medium":
        return "🟡", "#f57c00", "#fff3e0"
    return "🟢", "#2e7d32", "#e8f5e9"
