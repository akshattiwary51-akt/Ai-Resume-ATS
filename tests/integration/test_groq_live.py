"""Optional live Groq checks. Skipped unless GROQ_API_KEY is set.

Run:  set GROQ_API_KEY=...   then   python -m pytest tests/integration/test_groq_live.py -m groq_live -v
Prints/records only the date, model and outcome - never the key or resume text.
"""
import datetime
import os

import pytest

from backend.services import groq_provider as gp

pytestmark = [pytest.mark.groq_live, pytest.mark.integration,
              pytest.mark.skipif(not os.getenv("GROQ_API_KEY"), reason="GROQ_API_KEY not set")]

REPORT = os.getenv("GROQ_LIVE_REPORT", "")


def _record(name, outcome):
    line = f"{datetime.date.today()} model={gp.model_name()} {name}: {outcome}"
    if REPORT:
        with open(REPORT, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def test_live_small_bullet_rewrite_and_structured_parse():
    out = gp.GroqProvider().rewrite_bullet("Worked on the billing API", role="Backend Engineer")
    assert out.rewritten_bullet.strip()
    _record("bullet_rewrite+structured_parse", "passed")


def test_live_provider_error_handling_with_bad_model():
    provider = gp.GroqProvider(model="this-model-does-not-exist", max_attempts=1)
    with pytest.raises(gp.ProviderError):
        provider.complete("Reply ok", "ok", max_tokens=5)
    _record("error_handling", "passed")
