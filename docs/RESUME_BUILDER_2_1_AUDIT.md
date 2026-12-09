# Resume Builder 2.1 audit

Baseline before 2.1 changes: **292 passed** (full suite, no failures) at the end of the 2.0 delivery.
Nothing below was assumed to work; each row names how it was verified. "NOT RUN" means it could not be executed here.

| # | Limitation found | Root cause | Files | Change | Verification |
|---|---|---|---|---|---|
| 1 | Supabase tables only existed if someone ran the SQL by hand; no way to check an environment | migrations were loose files with no tracking, no staging procedure, no RLS cross-user proof | `supabase/migrations/001-004`, `supabase/rollback/*`, `scripts/verify_supabase_staging.py`, `optimizer/store.py`, `resume_builder/service.py` | additive idempotent migration 004; manual rollbacks; staging verify script; two-user RLS test; controlled 503 errors that log the missing migration name but show users no database details | SQL executed on a real **local PostgreSQL** (`tests/integration/test_migrations_postgres.py`). Live Supabase staging: **NOT RUN** (no credentials) |
| 2 | Groq calls had three separate, inconsistent implementations (own retry loop in the optimizer, bare calls elsewhere) | no shared provider | `groq_parser.py`, `optimizer/llm.py`, `ai_enhancer.py`, NEW `groq_provider.py` | one provider: key from env only, configurable model, bounded retries, capped `retry-after`, JSON + pydantic validation with one repair attempt, truncation/empty handling, metadata-only logs, small-operation `rewrite_bullet`; callers keep deterministic fallbacks | 17 mocked unit tests. Live Groq: **NOT RUN** (no `GROQ_API_KEY`); `tests/integration/test_groq_live.py` is ready |
| 3 | Windows setup unproven; WeasyPrint failures looked like crashes | native GTK dependency, no docs/CI | `pdf_export.py` (already lazy), NEW workflow, `docs/WINDOWS_*` | confirmed lazy loading and `PdfUnavailable` -> 503; added Windows workflow (core job + separate PDF job) and docs | workflow YAML parsed; **workflow not executed** (no Windows runner here) |
| 4 | Drafts lived in Streamlit session state, lost on refresh/close | no client persistence | `frontend/services/offline_store.py`, `builder_sync.py`, `builder_model.py`, `views/builder.py`, `views/offline_ui.py`, component `offline_store` | IndexedDB per user, outbox with idempotency key, revision compare-and-set, section-level merge, conflict review, sign-out clears local data | unit tests + AppTest + **real Chromium** tests incl. browser restart (`RUN_BROWSER_TESTS=1`) |
| 5 | Custom sections ignored by ATS analysis | scorer read only fixed sections | `optimizer/document.py`, NEW `analysis_text.py` | custom sections contribute text, skills and keywords with a `Section.style`; keyword heuristics | `tests/test_custom_section_analysis.py` |
| 6 | Structure lost during optimization; legacy text-only resumes had no structure | optimizer worked on flat text | `render.py`, NEW `structured_edit.py`, `optimizer/service.py`, `resume_builder/service.py`, `builder_routes.py` | line-to-field refs keep the structure through suggestions; legacy rebuilt only after explicit approval (409 `recovery_review_required`) | `tests/test_structured_roundtrip.py` |
| 7 | DOCX only loosely validated | no XML/order checks | `optimizer/export.py` | zip + every XML part well-formed, heading text and order incl. custom sections, bullets, content coverage; Word COM script | `tests/test_docx_validation.py`. Real Word: **NOT RUN** (needs Windows + Word) |
| 8 | No test markers; live tests could be confused with the normal run | no config | `pytest.ini` | markers `unit, integration, groq_live, supabase_live, windows, browser, word` | `python -m pytest tests -v` runs clean with no services |

## Remaining limitations
* Live Supabase, live Groq, Windows CI and Word results were not obtained; they are not claimed.
* Browser fully offline: Streamlit needs its websocket, so the page cannot be *opened* offline; drafts persist and sync later.
* Custom-section analysis is keyword based, not semantic.
* Structured edits refuse AI suggestions on composite lines (counted in `skipped_unmapped`).
* Legacy text-only resumes are reconstructed with review, not faithfully.
