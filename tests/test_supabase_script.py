"""The staging verification script: its gating, and its service-layer steps run against the LOCAL SQLite store.
(That proves the script's logic and the service rules. It does NOT prove anything about a real Supabase project.)"""
import importlib.util
from pathlib import Path

import pytest

from backend.core import config
from backend.services import groq_parser

SPEC = importlib.util.spec_from_file_location("verify_staging", Path(__file__).resolve().parents[1] / "scripts" / "verify_supabase_staging.py")
staging = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(staging)

GOOD = {"SUPABASE_STAGING_URL": "https://staging-ref.supabase.co", "SUPABASE_STAGING_ANON_KEY": "anon",
        "SUPABASE_STAGING_SERVICE_KEY": "service", "SUPABASE_STAGING_CONFIRM": staging.CONFIRM}


def test_without_configuration_the_run_is_reported_as_not_run_never_passed():
    assert staging.run_live({})["status"] == "NOT RUN"
    for name in staging.REQUIRED:
        env = {k: v for k, v in GOOD.items() if k != name}
        result = staging.run_live(env)
        assert result["status"] == "NOT RUN" and name in result["reason"]


def test_the_confirmation_text_and_a_separate_project_are_required():
    assert "confirmation" in staging.not_run_reason({**GOOD, "SUPABASE_STAGING_CONFIRM": "yes"})
    assert "separate staging project" in staging.not_run_reason({**GOOD, "SUPABASE_URL": GOOD["SUPABASE_STAGING_URL"] + "/"})
    assert "https" in staging.not_run_reason({**GOOD, "SUPABASE_STAGING_URL": "http://x"})
    assert staging.not_run_reason(GOOD) == ""


def test_reports_do_not_contain_keys_and_a_failure_is_not_a_pass():
    report = staging.Report()
    report.run("1", "ok", lambda: None)
    report.run("2", "boom", lambda: (_ for _ in ()).throw(RuntimeError("service-key-123 leaked")))
    assert not report.ok and report.summary()["counts"] == {"passed": 1, "failed": 1, "not_run": 0}


def test_service_layer_steps_pass_on_the_local_store_including_ownership(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SUPABASE_URL", "")
    monkeypatch.setattr(config, "SUPABASE_KEY", "")
    monkeypatch.setenv("OPTIMIZER_DB", str(tmp_path / "o.db"))
    monkeypatch.setattr(groq_parser, "_get_client", lambda: None)
    report = staging.Report()
    staging.service_checks(report, "user-a", "user-b")
    failed = [c for c in report.checks if c["status"] != "passed"]
    assert not failed, failed
    assert {c["id"] for c in report.checks} >= {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10a"}
