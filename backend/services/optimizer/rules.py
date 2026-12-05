"""Deterministic wording rules. Every rule keeps the facts of the input line."""
import re
from typing import List, Optional, Tuple

from backend.services.scoring_engine import ACTION_VERBS, BULLET_RE
from backend.services.skill_taxonomy import extract_skills_from_text

# Weak openers replaced without upgrading the candidate's level of ownership.
OPENERS = (
    (r"^(?:helped|assisted)\s+(?:with|in)\s+(?=\w+ing\b)", "Contributed to "),
    (r"^(?:helped|assisted)\s+(?:with|in)\s+", "Assisted with "),
    (r"^(?:helped|assisted)\s+", "Assisted "),
    (r"^(?:was\s+)?involved\s+in\s+", "Contributed to "),
    (r"^worked\s+on\s+", "Contributed to "),
    (r"^(?:was\s+)?responsible\s+for\s+", "Handled "),
)
SPELLING = {
    "recieve": "receive", "recieved": "received", "seperate": "separate", "definately": "definitely",
    "occured": "occurred", "enviroment": "environment", "managment": "management",
    "developement": "development", "sucessful": "successful", "sucessfully": "successfully",
    "acheived": "achieved", "analysed data's": "analysed data", "wich": "which", "teh": "the",
    "experiance": "experience", "responsiblity": "responsibility", "maintainance": "maintenance",
}
CASING = ("Python", "JavaScript", "TypeScript", "PostgreSQL", "MySQL", "MongoDB", "FastAPI",
          "Django", "GitHub", "Docker", "Kubernetes", "SQL", "HTML", "CSS", "AWS", "API", "APIs",
          "Java", "Linux")
FILLERS = ((r"\bin order to\b", "to"), (r"\bsuccessfully\s+", ""), (r"\bvarious\s+", ""),
           (r"\ba number of\b", "several"), (r"\bdue to the fact that\b", "because"),
           (r"\butili[sz]ed\b", "used"), (r"\butili[sz]ing\b", "using"))


def split_bullet(line: str) -> Tuple[str, str]:
    marker = BULLET_RE.match(line)
    return (marker.group(), line[marker.end():]) if marker else ("", line)


def grammar(body: str, sentence: bool) -> Tuple[str, List[str]]:
    reasons, text = [], body
    new = re.sub(r"[ \t]{2,}", " ", text)
    new = re.sub(r"[ \t]+([,.;:])(?=\s|$)", r"\1", new)
    new = re.sub(r",(?=[A-Za-z])", ", ", new)
    if new != text:
        text, _ = new, reasons.append("Fixed spacing and punctuation.")
    new = re.sub(r"\b([A-Za-z]+)\s+\1\b", r"\1", text, flags=re.IGNORECASE)
    if new != text:
        text, _ = new, reasons.append("Removed a repeated word.")
    new = text
    for wrong, right in SPELLING.items():
        new = re.sub(rf"\b{wrong}\b", lambda m: right.capitalize() if m.group()[0].isupper() else right,
                     new, flags=re.IGNORECASE)
    if new != text:
        text, _ = new, reasons.append("Corrected spelling.")
    new = text
    for term in CASING:
        # Not inside URLs, e-mail addresses or file names.
        new = re.sub(rf"(?<![\w./@\-]){term}(?![\w@\-]|\.\w)", term, new, flags=re.IGNORECASE)
    new = re.sub(r"\brest(?=\s+apis?\b)", "REST", new, flags=re.IGNORECASE)   # not "the rest"
    if new != text:
        text, _ = new, reasons.append("Used standard capitalisation for technology names.")
    if sentence and text:
        if text[0].islower() and not re.match(r"[a-z]+[A-Z]|\w+\.\w+", text.split()[0]):
            text = text[0].upper() + text[1:]
            reasons.append("Capitalised the first letter.")
        if text[-1] not in ".!?:;)" and len(text.split()) >= 5:
            text += "."
            reasons.append("Added closing punctuation.")
    return text, reasons


def stronger_opening(body: str) -> Tuple[str, List[str]]:
    text = re.sub(r"^I\s+(?:have\s+)?", "", body)
    reasons = ["Removed first-person wording."] if text != body else []
    for pattern, replacement in OPENERS:
        new, count = re.subn(pattern, replacement, text, flags=re.IGNORECASE)
        if count:
            text = new
            reasons.append("Replaced a weak opener with a direct verb.")
            break
    return text[:1].upper() + text[1:], reasons


def concise(body: str) -> Tuple[str, List[str]]:
    text = body
    for pattern, replacement in FILLERS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text, (["Removed filler words."] if text != body else [])


def use_terminology(body: str, jd_terms: dict) -> Tuple[str, List[str]]:
    """Swap an alias for the job description's wording of the *same* skill."""
    text, reasons = body, []
    for record in extract_skills_from_text(body):
        wanted = jd_terms.get(record["name"])
        written = record["matched_as"]
        if wanted and written.lower() != wanted.lower():
            new = re.sub(rf"(?<![\w./@\-]){re.escape(written)}(?![\w\-]|\.\w)", wanted, text)
            if new != text:
                text = new
                reasons.append(f"Used the job description's term '{wanted}' for '{written}' (same skill).")
    return text, reasons


ACTIONS = ("professional", "technical", "action_verbs", "concise", "readability", "achievement",
           "specificity", "tailor", "grammar", "clarity")

QUESTIONS = {
    "technical": "Which tools, languages or methods did you actually use here?",
    "specificity": "What exactly did you build or do (component, feature, data)?",
    "achievement": "What was the outcome? Give a real figure only if you measured it.",
    "tailor": "Did this work involve anything the job asks for? Describe it in your own words.",
}


def rewrite(line: str, mode: str, jd_terms: Optional[dict] = None, action: Optional[str] = None,
            sentence: bool = True) -> Tuple[str, List[str], List[str]]:
    """Return (proposed line, reasons, questions for the candidate)."""
    marker, body = split_bullet(line)
    reasons: List[str] = []
    stronger = mode != "conservative" or action in ("professional", "action_verbs", "clarity", "achievement")
    shorter = mode == "balanced" or mode == "keyword" or action in ("concise", "readability", "clarity")
    terms = jd_terms if (mode != "conservative" or action == "tailor") else None

    for step, enabled in ((stronger_opening, stronger and sentence), (concise, shorter and sentence)):
        if enabled:
            body, why = step(body)
            reasons += why
    if terms:
        body, why = use_terminology(body, terms)
        reasons += why
    body, why = grammar(body, sentence)
    reasons += why

    questions = [QUESTIONS[action]] if action in QUESTIONS else []
    words = body.split()
    if sentence and len(words) < 7:
        questions.append("This statement is very short. What did you do, with what, and for what purpose?")
    elif sentence and words and words[0].lower().strip(".,:") not in ACTION_VERBS and not questions:
        questions.append("Which action did you personally take? Start the statement with it.")
    return marker + body, list(dict.fromkeys(reasons)), questions
