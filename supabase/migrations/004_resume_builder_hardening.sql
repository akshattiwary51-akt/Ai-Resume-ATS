-- Resume Builder 2.1 hardening. Run AFTER 001 and 003. Safe to run more than once.
-- Nothing here drops, rewrites or deletes data. Existing rows are not re-checked (constraints are NOT VALID).

do $$
begin
    if to_regclass('public.resume_versions') is null then
        raise exception 'Run 001_resume_optimizer.sql first: public.resume_versions does not exist';
    end if;
    if to_regclass('public.resume_drafts') is null then
        raise exception 'Run 003_resume_builder_v2.sql first: public.resume_drafts does not exist';
    end if;
end $$;

-- Looking up "later versions" and cascading deletes walks parent_id; it had no index.
create index if not exists resume_versions_parent on public.resume_versions (parent_id);

-- Same size guard drafts already have, for new version rows only (existing rows are left alone).
do $$
begin
    if not exists (select 1 from pg_constraint where conname = 'resume_versions_size'
                   and conrelid = 'public.resume_versions'::regclass) then
        alter table public.resume_versions
            add constraint resume_versions_size check (pg_column_size(data) < 4000000) not valid;
    end if;
end $$;

-- A small ledger so an administrator can see what has been applied. Only the service role can read it.
create table if not exists public.app_migrations (
    name        text primary key,
    applied_at  timestamptz not null default now()
);
alter table public.app_migrations enable row level security;     -- no policies: no direct client access

insert into public.app_migrations (name)
select m.name from (values
    ('001_resume_optimizer', to_regclass('public.resume_versions')),
    ('002_analyses',         to_regclass('public.analyses')),
    ('003_resume_builder_v2', to_regclass('public.resume_drafts'))
) as m(name, present)
where m.present is not null
on conflict (name) do nothing;

insert into public.app_migrations (name) values ('004_resume_builder_hardening')
on conflict (name) do nothing;
