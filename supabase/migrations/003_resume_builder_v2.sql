-- Resume Builder 2.0: persistent drafts with revision numbers.
-- Run AFTER 001_resume_optimizer.sql (and 002_analyses.sql if you use history).
-- Safe to run more than once. Existing tables and data are not changed or dropped.

do $$
begin
    if to_regclass('public.resume_versions') is null then
        raise exception 'Run 001_resume_optimizer.sql first: public.resume_versions does not exist';
    end if;
end $$;

create table if not exists public.resume_drafts (
    id                   text primary key,
    user_id              text not null,
    base_version_id      text references public.resume_versions(id) on delete set null,
    client_key           text,                                   -- idempotency key for repeated creates
    name                 text not null,
    data                 jsonb not null,
    revision             integer not null default 1 check (revision >= 1),
    status               text not null default 'active' check (status in ('active', 'finalized')),
    finalized_version_id text references public.resume_versions(id) on delete set null,
    created_at           timestamptz not null default now(),
    updated_at           timestamptz not null default now(),
    last_autosave_at     timestamptz,
    constraint resume_drafts_size check (pg_column_size(data) < 2000000)
);

create unique index if not exists resume_drafts_user_key on public.resume_drafts (user_id, client_key)
    where client_key is not null;
create index if not exists resume_drafts_user_updated on public.resume_drafts (user_id, status, updated_at desc);
create index if not exists resume_drafts_base on public.resume_drafts (base_version_id);

create or replace function public.resume_drafts_touch() returns trigger as $$
begin
    new.updated_at = now();
    return new;
end $$ language plpgsql;
drop trigger if exists resume_drafts_touch on public.resume_drafts;
create trigger resume_drafts_touch before update on public.resume_drafts
    for each row execute function public.resume_drafts_touch();

-- The backend uses the service-role key (which bypasses RLS) and filters every query by user_id.
-- RLS additionally stops any direct client access to another user's drafts.
alter table public.resume_drafts enable row level security;
drop policy if exists own_drafts_select on public.resume_drafts;
create policy own_drafts_select on public.resume_drafts for select using (auth.uid()::text = user_id);
drop policy if exists own_drafts_insert on public.resume_drafts;
create policy own_drafts_insert on public.resume_drafts for insert with check (auth.uid()::text = user_id);
drop policy if exists own_drafts_update on public.resume_drafts;
create policy own_drafts_update on public.resume_drafts for update
    using (auth.uid()::text = user_id) with check (auth.uid()::text = user_id);
drop policy if exists own_drafts_delete on public.resume_drafts;
create policy own_drafts_delete on public.resume_drafts for delete using (auth.uid()::text = user_id);
