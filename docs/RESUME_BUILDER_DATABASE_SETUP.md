# Resume Builder database setup

Run in the Supabase SQL editor, in this order, once:
1. `supabase/migrations/001_resume_optimizer.sql`
2. `supabase/migrations/002_analyses.sql` (only if you use the history feature)
3. `supabase/migrations/003_resume_builder_v2.sql`

`003` is safe to repeat and never drops or changes existing tables. It adds `resume_drafts` with row-level security (each user can read and write only rows whose `user_id` equals `auth.uid()`), a unique `(user_id, client_key)` index, revision and size checks, and an `updated_at` trigger.

The backend uses the service key on the server only; it is never sent to the browser. The app does not run migrations itself.

If the migration is missing, the builder shows "not set up yet" with this file's name; the exact missing table is written to the server log only. After running it, press "Check again".

Status: these SQL files have been read and tested logically but never executed against a real Supabase project from this environment. Run them on a staging project first.


## Migration 004, rollback and staging verification (2.1)

* `supabase/migrations/004_resume_builder_hardening.sql` is additive and idempotent. Apply it with the SQL editor
  or the Supabase CLI **as a database owner** - never from the application. Production needs explicit human approval.
* Rollbacks live in `supabase/rollback/` (read its README first; they are destructive and manual).
* Verify on a **staging** project: set `SUPABASE_STAGING_*` (see `.env.example`), then
  `python scripts/verify_supabase_staging.py` and `python -m pytest tests/integration -m supabase_live -v`.
  The two-user RLS test proves user B cannot read or change user A's drafts.
* Status in this change: the SQL was run against a real local PostgreSQL (`tests/integration/test_migrations_postgres.py`);
  live Supabase verification was **NOT RUN** (no credentials were available).
