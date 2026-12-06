import logging
import httpx
import json
from datetime import datetime, timezone
from typing import List, Optional, Dict

logger = logging.getLogger('ats_resume_scorer')

from backend.core.config import SUPABASE_URL, SUPABASE_KEY

def _get_headers():
    if not SUPABASE_URL or not SUPABASE_KEY:
        return None
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation"
    }

async def save_analysis(
    user_id: str,
    filename: str,
    analysis_result: Dict,
    job_title: Optional[str] = None
) -> Optional[str]:
    headers = _get_headers()
    if not headers:
        return None

    def _json_default(o):
        if hasattr(o, 'model_dump'):
            return o.model_dump()
        return str(o)
    stored = {k: v for k, v in analysis_result.items() if k != "parsed_resume"}
    parsed = analysis_result.get("parsed_resume") or {}
    stored["parsed_resume"] = {k: v for k, v in parsed.items() if not k.startswith("_")}
    serializable_result = json.loads(json.dumps(stored, default=_json_default))

    # The target title is what the user supplied; a past role on the resume is not it.
    target_title = job_title or "Resume Analysis"

    doc = {
        "user_id": user_id,
        "filename": filename,
        "job_title": target_title,
        "ats_score": serializable_result.get("ats_score", 0),
        "keyword_match": serializable_result.get("keyword_match") or 0,
        "missing_keywords": serializable_result.get("missing_keywords", []),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "analysis_result": serializable_result,
    }

    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/analyses"
    
    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(url, headers=headers, json=doc)
            response.raise_for_status()
            data = response.json()
            if data and len(data) > 0:
                inserted_id = str(data[0].get("id"))
                logger.info(f"Saved analysis for user {user_id}: {inserted_id}")
                return inserted_id
            return None
    except Exception as exc:
        logger.error(f"Failed to save analysis to Supabase: {exc}")
        return None

class HistoryError(RuntimeError):
    """History storage could not be reached or refused the request."""


def _history_item(doc: Dict) -> Dict:
    return {
        "id": str(doc.get("id")),
        "filename": doc.get("filename") or "resume",
        "resume_name": doc.get("filename") or "resume",
        "job_title": doc.get("job_title") or "Resume Analysis",
        "ats_score": doc.get("ats_score") or 0,
        "keyword_match": doc.get("keyword_match") or 0,
        "missing_keywords": doc.get("missing_keywords") or [],
        "date": doc.get("created_at") or "",
        "created_at": doc.get("created_at") or "",
        "analysis_result": doc.get("analysis_result") or {},
    }


async def _request(method: str, headers: Dict, params: Dict) -> List[Dict]:
    """Rows returned by Supabase. An ID it cannot parse matches nothing."""
    url = f"{SUPABASE_URL.rstrip('/')}/rest/v1/analyses"
    try:
        async with httpx.AsyncClient() as client:
            response = await getattr(client, method)(url, headers=headers, params=params)
            if response.status_code == 400 and "id" in params:
                return []
            response.raise_for_status()
            return response.json()
    except Exception as exc:
        logger.error(f"History {method} failed: {type(exc).__name__}")
        raise HistoryError("History storage is unavailable") from exc


async def get_user_history(user_id: str, limit: int = 50, offset: int = 0) -> List[Dict]:
    headers = _get_headers()
    if not headers:
        return []
    rows = await _request("get", headers, {"user_id": f"eq.{user_id}", "order": "created_at.desc,id.desc",
                                           "limit": limit, "offset": offset})
    return [_history_item(row) for row in rows]


async def get_analysis(analysis_id: str, user_id: str) -> Optional[Dict]:
    headers = _get_headers()
    if not headers:
        return None
    rows = await _request("get", headers, {"id": f"eq.{analysis_id}", "user_id": f"eq.{user_id}"})
    return _history_item(rows[0]) if rows else None


async def delete_analysis(analysis_id: str, user_id: str) -> bool:
    """True only if a row owned by this user was actually deleted."""
    headers = _get_headers()
    if not headers:
        return False
    return bool(await _request("delete", headers, {"id": f"eq.{analysis_id}", "user_id": f"eq.{user_id}"}))
