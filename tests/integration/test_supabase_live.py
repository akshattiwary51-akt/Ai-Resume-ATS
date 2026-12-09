"""LIVE Supabase staging verification. Skipped unless the staging variables are set (see
scripts/verify_supabase_staging.py). Needs real credentials and network access."""
import importlib.util
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.supabase_live

SPEC = importlib.util.spec_from_file_location("verify_staging", Path(__file__).resolve().parents[2] / "scripts" / "verify_supabase_staging.py")
staging = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(staging)

REASON = staging.not_run_reason()
pytestmark = [pytest.mark.supabase_live, pytest.mark.skipif(bool(REASON), reason=f"Supabase staging not configured ({REASON})")]


def test_resume_builder_against_real_staging_project():
    result = staging.run_live()
    failed = [c for c in result.get("checks", []) if c["status"] != "passed"]
    assert result["status"] == "PASSED", failed
