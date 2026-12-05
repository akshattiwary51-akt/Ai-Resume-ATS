-- Resume optimizer storage. Adds two new tables; existing tables are not touched.
-- Run once in the Supabase SQL editor.
create table if not exists public.resume_versions (
    id          text primary key,
    user_id     text not null,
    parent_id   text references public.resume_versions(id) on delete cascade,
    applied     boolean not null default false,   -- unused; kept for a uniform shape
    data        jsonb not null,
    created_at  timestamptz not null default now()
);
create table if not exists public.optimization_sessions (
    id          text primary key,
    user_id     text not null,
    parent_id   text references public.resume_versions(id) on delete cascade,
    applied     boolean not null default false,
    data        jsonb not null,
    created_at  timestamptz not null default now()
);
create index if not exists resume_versions_user on public.resume_versions (user_id, created_at desc);
create index if not exists optimization_sessions_user on public.optimization_sessions (user_id, created_at desc);

-- The backend uses the service-role key (which bypasses RLS) and filters by user_id.
-- These policies stop direct client access to other users' rows.
alter table public.resume_versions enable row level security;
alter table public.optimization_sessions enable row level security;
drop policy if exists own_versions on public.resume_versions;
create policy own_versions on public.resume_versions for select using (auth.uid()::text = user_id);
drop policy if exists own_sessions on public.optimization_sessions;
create policy own_sessions on public.optimization_sessions for select using (auth.uid()::text = user_id);
