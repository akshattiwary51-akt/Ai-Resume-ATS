"""Career helpers built from one saved resume version. Deterministic and offline."""
import json
from pathlib import Path
from typing import Dict, List

from backend.services.optimizer import analysis, service
from backend.services.scoring_engine import BULLET_RE

PROFILES_PATH = Path(__file__).resolve().parents[1] / "data" / "role_profiles.json"
MIN_MATCHED = 2
ROLE_NOTE = ("Compares your skills with a short fixed list for each role. It is a starting point for "
             "exploring roles, not a measure of your fit or chance of being hired.")


def recommend_roles(evidenced: List[str], listed_only: List[str], limit: int = 5) -> List[Dict]:
    """Rank roles by skill overlap. A skill only listed counts half as much as one shown in use."""
    roles = []
    for role, core in json.loads(PROFILES_PATH.read_text(encoding="utf-8")).items():
        shown = [s for s in core if s in evidenced]
        listed = [s for s in core if s in listed_only]
        if len(shown) + len(listed) < MIN_MATCHED:
            continue
        roles.append({"role": role,
                      "overlap": round(100 * (len(shown) + 0.5 * len(listed)) / len(core)),
                      "shown_in_use": shown, "listed_only": listed,
                      "not_found": [s for s in core if s not in shown and s not in listed]})
    return sorted(roles, key=lambda r: (-r["overlap"], r["role"]))[:limit]


def profile(user_id: str, version_id: str) -> Dict:
    """Facts taken from the resume, used to prefill the career tools."""
    document = service.get_document(user_id, version_id)
    records = analysis.evaluate(document.to_text())["validation"]["skill_records"]
    evidenced = [r["canonical"] for r in records if r["evidence_status"] in analysis.EVIDENCED]
    listed_only = [r["canonical"] for r in records if r["canonical"] not in evidenced]
    highlights = [BULLET_RE.sub("", line).strip() for section in document.sections
                  if section.name in ("experience", "projects")
                  for line in section.lines if BULLET_RE.match(line)]
    header = document.find("header")
    first = header.lines[0] if header and header.lines else ""
    name = first if "@" not in first and not any(c.isdigit() for c in first) and len(first) <= 60 else ""
    return {"candidate_name": name, "skills_evidenced": evidenced, "skills_listed_only": listed_only,
            "highlights": highlights, "roles": recommend_roles(evidenced, listed_only),
            "role_note": ROLE_NOTE}
