"""
Fact-preservation checks for proposed text.

``blocking``  — a number, technology, name or larger role that the sources do not
                contain. Generated text with any of these is discarded.
``review``    — other new content words. Shown to the user for confirmation.

This is a lexical check. It cannot prove that two sentences mean the same thing,
which is why nothing is applied without the user's approval.
"""
import re
from typing import Dict, List

from backend.services.scoring_engine import STOPWORDS
from backend.services.skill_taxonomy import extract_skills_from_text

# Words that claim a bigger role, scale or business outcome.
ESCALATION = frozenset("""
led lead leading managed manage managing spearheaded architected owned directed headed mentored
supervised pioneered founded launched scaled team teams revenue sales profit cost savings customers
users clients million billion production enterprise senior expert expertise extensive proven
certified degree award winning significantly dramatically improved increased reduced optimized
optimised accelerated boosted saved performance efficiency scalability reliability
""".split())

# Neutral wording that adds no factual claim.
NEUTRAL = frozenset("""
the a an and or of to for with in on at by from as is are was were using used use via through that
this which while also including handled contributed assisted supported worked developed built
created wrote implemented designed completed prepared maintained performed carried out functionality
""".split())

NUMBER_WORDS = ("one two three four five six seven eight nine ten eleven twelve twenty thirty "
                "forty fifty hundred thousand dozen double doubled triple tripled half").split()


def _stem(word: str) -> str:
    for suffix in ("ing", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def _words(text: str) -> List[str]:
    return [w.strip(".'-") for w in re.findall(r"[A-Za-z][A-Za-z0-9+#.'\-]*", text)]


def _numbers(text: str) -> set:
    found = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    return found | {w for w in re.findall(r"[a-z]+", text.lower()) if w in NUMBER_WORDS}


def skills_in(text: str) -> set:
    return {record["name"] for record in extract_skills_from_text(text)}


def check_facts(proposed: str, sources: str) -> Dict[str, List[str]]:
    blocking: List[str] = []
    review: List[str] = []

    for number in sorted(_numbers(proposed) - _numbers(sources)):
        blocking.append(f"new number '{number}'")
    new_skills = skills_in(proposed) - skills_in(sources)
    for skill in sorted(new_skills):
        blocking.append(f"new technology or skill '{skill}'")

    known = {_stem(w.lower()) for w in _words(sources)}
    skill_words = {w.lower() for s in skills_in(proposed) for w in _words(s)}
    for position, word in enumerate(_words(proposed)):
        lower = word.lower()
        if not lower or _stem(lower) in known or lower in skill_words:
            continue
        if lower in ESCALATION:
            blocking.append(f"stronger claim '{word}'")
        elif lower in NEUTRAL or lower in STOPWORDS or len(lower) < 3:
            continue
        elif position and word[0].isupper():
            blocking.append(f"new name '{word}'")
        else:
            review.append(word)
    return {"blocking": list(dict.fromkeys(blocking)), "review": list(dict.fromkeys(review))}
