# Resume Builder 2.0

Everything lives under `/api/v1/resume-builder` (code: `backend/services/resume_builder/`, `backend/api/builder_routes.py`; screen: `frontend/views/builder.py`).

## Run it
```
python -m uvicorn backend.main:app --port 8000
python -m streamlit run frontend/streamlit_app.py --server.port 8501
python -m pytest -q
```
Run the database migrations first when using Supabase: see [RESUME_BUILDER_DATABASE_SETUP.md](RESUME_BUILDER_DATABASE_SETUP.md). Without Supabase a local SQLite file (`OPTIMIZER_DB`) is used.

## API
| Method and path | Purpose |
|---|---|
| GET `/status` | Is storage ready; limits, export availability, templates |
| POST `/preview` | Check and preview unsaved data. Stores nothing |
| POST `/drafts` | Create a draft (idempotent by `client_key`) |
| GET `/drafts`, GET/PATCH/DELETE `/drafts/{id}` | List, read, autosave (needs `revision`), delete |
| GET `/drafts/{id}/preview` | Draft preview, labelled DRAFT |
| POST `/drafts/{id}/finalize` | Save the draft as a new version |
| GET `/resumes`, GET/PATCH/DELETE `/resumes/{id}` | List, read, rename, delete (409 if later versions exist unless `cascade=true`) |
| POST `/resumes/{id}/edit`, `/duplicate`, `/restore` | Open for editing, copy, restore as new version |

Errors: 409 `revision_conflict` (with `current_revision`), 422 `invalid_resume` (with `issues`), 413 too large, 503 `schema_missing` (migration not run), 429 rate limit.

## Autosave
- The screen keeps the form in memory and checks every 3 seconds. A save happens after 2 seconds without changes.
- First save creates the draft with a random `client_key`; retries reuse it, so no duplicate drafts.
- Later saves send the draft's `revision`; the server only accepts the current one (compare-and-set).
- Statuses shown: New resume, Unsaved changes, Saving..., Saved, Offline changes pending, Save failed, Recovering draft.
- Offline: changes stay on the page, retried with growing delay (2 s up to 60 s). They are held in memory only, so closing the tab while offline loses them; the page warns about this.
- Conflict (another tab saved first): saving stops and you choose "load latest" or "keep mine".
- The URL carries `?draft=<id>`, so a refresh reopens the draft.
- Leaving with unsaved changes tries one save first, then asks.

## Rules
- Drafts are not versions. Only "Save as new version" creates one; it blocks while the resume has errors.
- Exports use saved versions only. Draft previews carry a DRAFT label.
- Nothing is generated or filled in. Typed text is shown with `st.text`, never as HTML.
- Resume text is never written to logs.

## Limits (environment variables)
`BUILDER_MAX_PAYLOAD_BYTES` 400000, `_ENTRIES` 100, `_BULLETS` 60, `_LINE_CHARS` 600, `_TEXT_CHARS` 5000, `_CUSTOM_SECTIONS` 30, `_SKILLS` 200, `_DRAFTS` 50, `RATE_LIMIT_AUTOSAVE` 120 per minute.

## Date rules
Precision is kept: year, month and year, exact date, or written text (kept as typed, not checked). Years 1900-2100. An end before its start is an error; "currently here" removes the end date; a future start is a warning; expected graduation is separate from the end date; an impossible day (31 February) is an error; an unknown date is allowed. Legacy free text such as "Jan 2023" is parsed when possible, otherwise kept as text.


## Offline drafts and sync (2.1)

Edits are written to the browser's IndexedDB (per signed-in user) before anything is sent, and queued in an
outbox with an idempotency `client_key`. After a refresh, a closed tab or a browser restart the draft is restored
and the outbox is replayed when the backend is reachable. Each save carries the revision it was based on; if the
server copy moved on (another device) the conflict is merged per section and anything ambiguous is shown for review
instead of being overwritten. Signing out clears the local copy. Limitation: Streamlit needs its websocket, so the
page itself cannot be *opened* with no connection at all; drafts survive and sync once it returns.

## Custom sections, structure and recovery (2.1)
Custom sections are analysed by the ATS scorer (keyword-based heuristics, see `analysis_text.py`). The structured
resume is kept through optimization (AI suggestions are mapped line-to-field; composite lines that cannot be mapped
safely are skipped and counted, never guessed). A legacy text-only resume is rebuilt with `approve_recovery`
(HTTP 409 `recovery_review_required` until the user confirms).

## Groq provider (2.1)
`backend/services/groq_provider.py`: key from `GROQ_API_KEY` only, model from `GROQ_MODEL`, bounded retries,
`retry-after` honoured but capped, one JSON repair attempt, metadata-only logs, deterministic fallbacks in callers.
Small operations send just the bullet, not the resume.
