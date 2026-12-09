-- Undo 003_resume_builder_v2.sql. DESTRUCTIVE for drafts: export public.resume_drafts first if you need them.
-- Saved versions are not touched.
drop table if exists public.resume_drafts cascade;
drop function if exists public.resume_drafts_touch();
