-- Undo 004_resume_builder_hardening.sql. Keeps all resume data.
drop index if exists public.resume_versions_parent;
alter table public.resume_versions drop constraint if exists resume_versions_size;
drop table if exists public.app_migrations;
