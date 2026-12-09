# Resume Builder 2.1 test report

Environment: Linux container, Python 3.11, no Windows, no Word, no Groq key, no Supabase credentials.
Run date: 2026-12-09. Command: `RUN_BROWSER_TESTS=1 python -m pytest tests -q`.

## Result of the full run
**402 passed, 0 failed, 4 skipped** (baseline before 2.1: 292 passed).
The normal command `python -m pytest tests -v` (no env vars) skips the 2 browser tests as well and needs no live service.

One earlier full run showed 1 browser failure (a Playwright click timeout). That run came straight after a
timed-out run that had left server/browser processes behind, which is the likely cause but was not proven.
After cleaning up, the browser tests passed on two further runs, alone and inside the full suite.

## Passed (executed)
Unit and API tests; mocked Groq provider (17); DOCX structural validation; offline sync engine and bridge;
Streamlit AppTest UI tests; custom-section ATS analysis; structured round-trip; migrations 001-004 executed on a
real local PostgreSQL (not Supabase); 2 real-Chromium offline-recovery tests including a browser restart.

## Skipped (and why)
| Test | Reason |
|---|---|
| `test_groq_live.py` (2) | `GROQ_API_KEY` not set |
| `test_supabase_live.py` | `SUPABASE_STAGING_*` not set |
| `test_word_com.py` (real Word) | needs Windows + Microsoft Word + pywin32 |

## NOT RUN (no evidence exists; do not treat as passed)
* Live Groq calls.
* Live Supabase staging verification, including the two-user RLS test against a real project.
* The Windows GitHub Actions workflow (written and YAML-parsed only).
* Microsoft Word opening a generated DOCX.
* Any manual run on the owner's Windows 11 machine.

## Manually verified
None by a human. Browser behaviour was checked by automated Playwright tests only.

## Deliberate changes to older tests (disclosed)
The v1 storage-error test was replaced by a v2 equivalent, and the v1 screen test
`test_builder_screen_saves_what_was_entered` was removed from `tests/test_builder.py` because the new offline
UI test (`tests/test_builder_ui.py`) covers the same behaviour on the rewritten screen. No test was weakened to get a pass.
