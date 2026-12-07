# Resume Versions

The upload becomes an original version. Applying decisions creates a child version. Versions
are never edited, so "revert" simply returns the parent.

Each version stores: ID, parent ID, name, target role and company, creation time, mode,
approved changes (before and after), ATS score, job match score, job description and the
resume content itself (needed to compare and export).

## Storage
- **Supabase:** run `supabase/migrations/001_resume_optimizer.sql` once. It adds
  `resume_versions` and `optimization_sessions` and leaves existing tables alone.
- **Without Supabase:** a local SQLite file at `backend/local_data/optimizer.db`
  (git-ignored, unencrypted, contains resume text).

Every query filters by the signed-in user. The backend uses the service-role key, so these
filters are the access control; row-level security additionally blocks direct client reads.

## Deletion and retention
Deleting a version also deletes its descendants and sessions. "Delete all my optimizer data"
removes both tables' rows for you. Nothing expires automatically. This does not delete the
older analysis history, which has its own delete buttons.

Scores stored on a version are those computed when it was created.

## Resume Builder 2.0 versions
- Every save from the builder inserts a new version; the parent is the version the draft was opened from, so the chain is v1 -> v2 -> v3. Nothing is overwritten.
- Each version records name, target role, change summary, status, source (`builder`, `duplicate`, `restore`, ...), timestamps and the parent id; `version_number` is its depth in the chain.
- Duplicate makes an independent copy; Restore makes a new version with an old version's content.
- Deleting a version that later versions came from is refused (409) unless `cascade=true`, which the screen offers with a warning.
- Optimizer-created child versions hold the text only, so Edit converts that text back into sections; check them before saving.
