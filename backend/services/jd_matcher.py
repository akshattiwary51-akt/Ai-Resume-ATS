"""Semantic similarity between resume and job description (informational only).

Match scoring lives in backend/services/scoring_engine.py.
"""
from typing import Optional

import numpy as np


def calculate_semantic_similarity(
    resume_text: str, jd_text: str, embedder: Optional[object] = None
) -> float:
    if embedder is None or not resume_text or not jd_text:
        return 0.0
    try:
        resume_emb = embedder.encode(resume_text[:5000], convert_to_tensor=False)
        jd_emb     = embedder.encode(jd_text[:5000], convert_to_tensor=False)

        similarity = np.dot(resume_emb, jd_emb) / (
            np.linalg.norm(resume_emb) * np.linalg.norm(jd_emb)
        )
        return float(np.clip(similarity, 0.0, 1.0))
    except Exception:
        return 0.0
