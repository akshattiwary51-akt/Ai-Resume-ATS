"""Verify the Resume Builder against a REAL Supabase STAGING project.

This script is NOT run by the normal test suite. It needs:
    SUPABASE_STAGING_URL          https://<staging-ref>.supabase.co
    SUPABASE_STAGING_ANON_KEY     the project's anon (public) key
    SUPABASE_STAGING_SERVICE_KEY  the project's service-role key (used here to create/delete two TEST users
                                  and by the backend's store; it is never printed or put in a report)
    SUPABASE_STAGING_CONFIRM      must be exactly: I_UNDERSTAND_THIS_IS_NOT_PRODUCTION
The migrations 001, 002 (optional), 003 and 004 must already have been applied to the staging project by a person.
Everything it writes is fake test content for two throw-away users, and is removed at the end.

    python scripts/verify_supabase_staging.py --report staging-report.json

Exit code 0 = every check passed, 1 = a check failed, 2 = NOT RUN (missing configuration).
"""
import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

CONFIRM = "I_UNDERSTAND_THIS_IS_NOT_PRODUCTION"
REQUIRED = ("SUPABASE_STAGING_URL", "SUPABASE_STAGING_ANON_KEY", "SUPABASE_STAGING_SERVICE_KEY",
            "SUPABASE_STAGING_CONFIRM")
SAMPLE = {"contact": {"name": "Staging Test"}, "summary": "Fake content for a staging check.",
          "skills": ["Python"], "experience": [{"id": "job-1", "title": "Tester", "company": "Example Co",
                                                "start": {"year": 2022, "month": 1}, "is_current": True,
                                                "bullets": ["Wrote automated checks"]}],
          "custom_sections": [{"id": "awards", "title": "Awards", "type": "bullets", "items": ["Fake award"]}],
          "section_order": ["summary", "skills", "experience", "awards"]}


def not_run_reason(env=None) -> str:
    """Why the live checks cannot start, or '' if they can."""
    env = os.environ if env is None else env
    missing = [name for name in REQUIRED if not env.get(name)]
    if missing:
        return "missing configuration: " + ", ".join(missing)
    if env["SUPABASE_STAGING_CONFIRM"] != CONFIRM:
        return "SUPABASE_STAGING_CONFIRM does not carry the required confirmation text"
    if not env["SUPABASE_STAGING_URL"].startswith("https://"):
        return "SUPABASE_STAGING_URL must be an https URL"
    prod = env.get("SUPABASE_URL", "")
    if prod and prod.rstrip("/") == env["SUPABASE_STAGING_URL"].rstrip("/"):
        return "SUPABASE_STAGING_URL equals SUPABASE_URL (your normal project); use a separate staging project"
    return ""


class Report:
    def __init__(self):
        self.checks: List[Dict[str, str]] = []

    def run(self, check_id: str, name: str, fn: Callable[[], Any]) -> Any:
        try:
            result = fn()
            self.checks.append({"id": check_id, "name": name, "status": "passed", "detail": ""})
            return result
        except AssertionError as exc:
            self.checks.append({"id": check_id, "name": name, "status": "failed", "detail": str(exc)[:300]})
        except Exception as exc:                                       # never include response bodies or keys
            self.checks.append({"id": check_id, "name": name, "status": "failed",
                                "detail": f"{type(exc).__name__}: {str(exc)[:200]}"})
        return None

    def skip(self, check_id: str, name: str, why: str) -> None:
        self.checks.append({"id": check_id, "name": name, "status": "not_run", "detail": why})

    @property
    def ok(self) -> bool:
        return all(c["status"] == "passed" for c in self.checks)

    def summary(self) -> Dict[str, Any]:
        counts = {s: sum(1 for c in self.checks if c["status"] == s) for s in ("passed", "failed", "not_run")}
        return {"checked_at": datetime.now(timezone.utc).isoformat(), "counts": counts, "checks": self.checks}


# ----------------------------------------------------------------------------- service-layer checks (steps 1-10)

class HasLaterVersions(Exception):
    pass


def _delete_resume(user_id: str, resume_id: str, cascade: bool):
    """Same rule as DELETE /resumes/{id}: refuse while later versions exist unless cascade is set."""
    from backend.services.optimizer import service as optimizer_service
    from backend.services.resume_builder import service
    if service.later_versions(user_id, resume_id) and not cascade:
        raise HasLaterVersions()
    return optimizer_service.delete_version(user_id, resume_id)


def service_checks(report: Report, user_a: str, user_b: str) -> None:
    """Steps 1-9 and the service-level part of 10, using whatever store is configured (Supabase in staging)."""
    from backend.services.optimizer import service as optimizer_service
    from backend.services.resume_builder import service

    key = "verify-" + uuid.uuid4().hex[:12]
    state: Dict[str, Any] = {}

    def create():
        draft = service.create_draft(user_a, SAMPLE, "Staging draft", key)
        assert draft["revision"] == 1 and draft["data"]["custom_sections"][0]["id"] == "awards"
        state["draft"] = draft
    report.run("1", "Create a resume draft", create)

    def fetch():
        assert service.get_draft(user_a, state["draft"]["id"])["name"] == "Staging draft"
        assert service.create_draft(user_a, SAMPLE, "again", key)["id"] == state["draft"]["id"]   # idempotent
    report.run("2", "Retrieve the draft (and a repeated create returns the same one)", fetch)

    def update():
        changed = {**SAMPLE, "summary": "Updated."}
        state["draft"] = service.autosave(user_a, state["draft"]["id"], state["draft"]["revision"], changed, None)
        assert state["draft"]["revision"] == 2
        try:
            service.autosave(user_a, state["draft"]["id"], 1, changed, None)
        except service.RevisionConflict:
            return
        raise AssertionError("a stale revision was accepted")
    report.run("3", "Update the draft; a stale revision is rejected", update)

    def finalize():
        done = service.finalize(user_a, state["draft"]["id"], state["draft"]["revision"], "Staging version")
        state["v1"] = done["version"]["version_id"]
        assert done["version"]["version_number"] == 1
    report.run("4", "Save a finalized resume version", finalize)

    def list_versions():
        assert any(r["version_id"] == state["v1"] for r in service.list_resumes(user_a))
        assert "Awards" in service.get_resume(user_a, state["v1"])["text"]
    report.run("5", "Retrieve resume versions", list_versions)

    def second():
        edit = service.edit(user_a, state["v1"])
        assert not edit.get("imported")
        state["edit"] = edit
        done = service.finalize(user_a, edit["id"], edit["revision"], "Staging v2")
        state["v2"] = done["version"]["version_id"]
        assert done["version"]["version_number"] == 2 and done["version"]["parent_id"] == state["v1"]
    report.run("6", "Create a subsequent version (v2 with parent v1)", second)

    def custom():
        stored = optimizer_service.get_store().get("resume_versions", state["v2"], user_a)["data"]
        assert stored["builder"]["custom_sections"][0]["items"] == ["Fake award"]
        assert stored["structure"] == "structured"
    report.run("7", "Retrieve custom sections from a stored version", custom)

    def delete_draft():
        temp = service.create_draft(user_a, SAMPLE, "to delete", "verify-" + uuid.uuid4().hex[:12])
        service.delete_draft(user_a, temp["id"])
        try:
            service.get_draft(user_a, temp["id"])
        except Exception:
            return
        raise AssertionError("draft still readable after deletion")
    report.run("8", "Delete a draft", delete_draft)

    def ownership():
        for call in (lambda: service.get_resume(user_b, state["v1"]), lambda: service.edit(user_b, state["v1"]),
                     lambda: _delete_resume(user_b, state["v1"], False)):
            try:
                call()
            except Exception:
                continue
            raise AssertionError("user B reached user A's resume through the service layer")
        assert not any(r["version_id"] in (state["v1"], state["v2"]) for r in service.list_resumes(user_b))
    report.run("10a", "Service layer: user B cannot read, edit or delete user A's resume", ownership)

    def delete_resume():
        try:
            _delete_resume(user_a, state["v1"], False)
            raise AssertionError("deleting a version that has later versions was allowed")
        except HasLaterVersions:
            pass
        _delete_resume(user_a, state["v2"], False)
        _delete_resume(user_a, state["v1"], False)
    report.run("9", "Delete resumes where permitted (blocked while later versions exist)", delete_resume)


# ----------------------------------------------------------------------------- RLS checks with real user tokens

def rls_checks(report: Report, base: str, anon: str, token_a: str, token_b: str, id_a: str) -> None:
    import httpx

    def headers(token):
        return {"apikey": anon, "Authorization": f"Bearer {token}", "Content-Type": "application/json",
                "Prefer": "return=representation"}

    row_id = "rls-" + uuid.uuid4().hex[:12]
    url = f"{base}/rest/v1/resume_drafts"
    body = {"id": row_id, "user_id": id_a, "name": "RLS check", "data": SAMPLE, "client_key": row_id}

    def own_insert():
        r = httpx.post(url, headers=headers(token_a), json=body, timeout=20)
        assert r.status_code in (200, 201), f"user A could not insert own row (HTTP {r.status_code})"
    report.run("10b", "RLS: user A can insert and read own draft", own_insert)

    def own_read():
        rows = httpx.get(url, headers=headers(token_a), params={"id": f"eq.{row_id}"}, timeout=20).json()
        assert len(rows) == 1
    report.run("10c", "RLS: user A reads own draft", own_read)

    def other_read():
        rows = httpx.get(url, headers=headers(token_b), params={"id": f"eq.{row_id}"}, timeout=20).json()
        assert rows == [], "user B can read user A's draft"
    report.run("10d", "RLS: user B cannot read user A's draft", other_read)

    def other_write():
        patched = httpx.patch(url, headers=headers(token_b), params={"id": f"eq.{row_id}"}, json={"name": "hacked"}, timeout=20)
        assert patched.status_code in (200, 204) and patched.json() == [] if patched.content else True
        deleted = httpx.delete(url, headers=headers(token_b), params={"id": f"eq.{row_id}"}, timeout=20)
        mine = httpx.get(url, headers=headers(token_a), params={"id": f"eq.{row_id}"}, timeout=20).json()
        assert len(mine) == 1 and mine[0]["name"] == "RLS check", "user B changed or deleted user A's draft"
        assert deleted.status_code in (200, 204)
    report.run("10e", "RLS: user B cannot update or delete user A's draft", other_write)

    def forged_insert():
        forged = {**body, "id": row_id + "x", "client_key": row_id + "x"}              # B writing a row owned by A
        r = httpx.post(url, headers=headers(token_b), json=forged, timeout=20)
        assert r.status_code in (401, 403), f"user B inserted a row owned by user A (HTTP {r.status_code})"
    report.run("10f", "RLS: user B cannot create a row owned by user A", forged_insert)

    def anonymous():
        r = httpx.get(url, headers={"apikey": anon, "Authorization": f"Bearer {anon}"}, params={"id": f"eq.{row_id}"}, timeout=20)
        assert r.status_code in (200, 401) and (r.status_code == 401 or r.json() == []), "anonymous access returned rows"
    report.run("10g", "RLS: unauthenticated clients see nothing", anonymous)

    def versions_read_only():
        r = httpx.post(f"{base}/rest/v1/resume_versions", headers=headers(token_a),
                       json={"id": "x" + row_id, "user_id": id_a, "data": {}}, timeout=20)
        assert r.status_code in (401, 403), f"clients can write resume_versions directly (HTTP {r.status_code})"
    report.run("10h", "RLS: clients cannot write saved versions directly", versions_read_only)

    httpx.delete(url, headers={"apikey": anon, "Authorization": f"Bearer {token_a}"}, params={"id": f"eq.{row_id}"}, timeout=20)


# ----------------------------------------------------------------------------- orchestration

def run_live(env=None) -> Dict[str, Any]:
    import httpx
    env = dict(os.environ if env is None else env)
    reason = not_run_reason(env)
    if reason:
        return {"status": "NOT RUN", "reason": reason}
    base, anon, service_key = (env["SUPABASE_STAGING_URL"].rstrip("/"), env["SUPABASE_STAGING_ANON_KEY"],
                               env["SUPABASE_STAGING_SERVICE_KEY"])
    from backend.core import config
    config.SUPABASE_URL, config.SUPABASE_KEY = base, service_key           # the backend store -> staging
    report, created = Report(), []
    admin = {"apikey": service_key, "Authorization": f"Bearer {service_key}", "Content-Type": "application/json"}
    password = uuid.uuid4().hex + "Aa1!"
    try:
        users = []
        for tag in ("a", "b"):
            email = f"rb-verify-{tag}-{uuid.uuid4().hex[:10]}@example.com"
            made = httpx.post(f"{base}/auth/v1/admin/users", headers=admin, timeout=20,
                              json={"email": email, "password": password, "email_confirm": True})
            made.raise_for_status()
            created.append(made.json()["id"])
            login = httpx.post(f"{base}/auth/v1/token?grant_type=password", timeout=20,
                               headers={"apikey": anon, "Content-Type": "application/json"},
                               json={"email": email, "password": password})
            login.raise_for_status()
            users.append((made.json()["id"], login.json()["access_token"]))
        (id_a, token_a), (id_b, token_b) = users
        from backend.services.resume_builder import service
        ready = report.run("0", "Storage is ready (all migrations applied)", lambda: _ready(service))
        if ready is None:
            for check_id, name in (("1-10", "All remaining checks"),):
                report.skip(check_id, name, "storage not ready; apply migrations 001-004 to staging first")
        else:
            service_checks(report, id_a, id_b)
            rls_checks(report, base, anon, token_a, token_b, id_a)
    finally:
        for user_id in created:                                              # remove the throw-away users
            try:
                httpx.delete(f"{base}/auth/v1/admin/users/{user_id}", headers=admin, timeout=20)
            except Exception:
                pass
    return {"status": "PASSED" if report.ok else "FAILED", **report.summary()}


def _ready(service):
    state = service.status()
    assert state["ready"], "the Resume Builder reports that storage is not ready"
    return True


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", help="write the JSON report to this file")
    args = parser.parse_args(argv)
    result = run_live()
    text = json.dumps(result, indent=2)
    print(text)
    if args.report:
        Path(args.report).write_text(text)
    return {"PASSED": 0, "FAILED": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
