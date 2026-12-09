# Rollback plan

These scripts are for an administrator to run by hand. Nothing runs them automatically. Take a database
backup (or export the tables) first: dropping a table deletes its rows for good.

| To undo | Run | What it removes | What it keeps |
|---|---|---|---|
| 004 | `rollback_004.sql` | the parent index, the size check, the ledger table | all resume data |
| 003 | `rollback_003.sql` | the `resume_drafts` table (unsaved drafts are lost) | saved versions, sessions, analyses |

Saved resume versions (`resume_versions`) are never touched by either script. Undo in reverse order: 004, then 003.
After a rollback the Resume Builder shows its "not set up yet" message until the migration is run again.
