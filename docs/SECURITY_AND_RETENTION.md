# Security, rate limits and retention (Phase J)

## Authorization
* Every `/api/v1` route needs a verified Supabase token except `GET /api/v1/health` and `GET /api/v1/skill-taxonomy`
  (and `GET /`). `tests/test_security_phase_j.py` walks the OpenAPI route list, so a new route that forgets
  authentication fails the suite.
* **Guest mode:** if neither `SUPABASE_URL` nor `SUPABASE_JWT_SECRET` is set, the server treats every caller as one
  shared guest user. That is for local use only. In production keep Supabase configured and `DEV_MODE` unset;
  with Supabase configured, tokens `dev-token`, `mock-token` and `anonymous` are rejected (tested).
* Tests cover garbage, wrongly signed, expired and wrong-audience tokens, and that user B gets 404 for user A's
  drafts and saved resumes (read, edit, rename, duplicate, delete). Error bodies contain no database or path details.

## Uploads
Encrypted PDFs get a clear 4xx message; unsupported file types are rejected (OCR is deliberately not supported).

## HTML in the UI
Resume-derived text placed in raw HTML (`detailed_feedback.py` titles and impact lines) is now escaped. The score card
already escaped its text. The remaining `unsafe_allow_html` uses contain only fixed markup or static CSS.

## Rate limits
Per user and per bucket (`ai`, `heavy`, `autosave`), sliding 60 s window. Default store is memory (per process).
`RATE_LIMIT_STORE=sqlite:/path/limits.db` shares counters between worker processes **on one machine** (tested with a
second process). Several machines would need a network store such as Redis: not built, not claimed. If the shared
store fails the request is allowed and a warning is logged, so a broken limiter cannot take the API down.

## Retention
* Saved resume versions, optimizer sessions and analyses are never deleted automatically; users remove them
  (Optimizer > Delete my data, per-item delete).
* Working drafts: finalized drafts older than 30 days and untouched active drafts older than 90 days can be purged.
  Local SQLite: `python scripts/purge_stale_drafts.py --db PATH` (dry run) then `--apply`.
  Supabase: `supabase/maintenance/purge_stale_drafts.sql`, manual and reviewed; never run automatically.
  Nothing schedules these; run them from your own scheduler if you want automation.
