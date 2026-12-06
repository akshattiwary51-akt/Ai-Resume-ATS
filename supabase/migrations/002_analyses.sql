-- Analysis history. Creates public.analyses if it is missing, and adds missing columns
-- if it already exists. No data is changed or deleted.
-- Back up the table first, then run once in the Supabase SQL editor.
create table if not exists public.analyses (
    id      uuid primary key default gen_random_uuid(),
    user_id text not null
);
alter table public.analyses add column if not exists filename         text;
alter table public.analyses add column if not exists job_title        text;
alter table public.analyses add column if not exists ats_score        double precision default 0;
alter table public.analyses add column if not exists keyword_match    double precision default 0;
alter table public.analyses add column if not exists missing_keywords jsonb default '[]'::jsonb;
alter table public.analyses add column if not exists analysis_result  jsonb default '{}'::jsonb;
alter table public.analyses add column if not exists created_at       timestamptz default now();

create index if not exists analyses_user_created on public.analyses (user_id, created_at desc);

-- The backend uses the service-role key (which bypasses RLS) and filters by user_id.
-- Existing policies are left in place: review them, since any permissive one still applies.
alter table public.analyses enable row level security;
drop policy if exists own_analyses on public.analyses;
create policy own_analyses on public.analyses for select using (auth.uid()::text = user_id::text);
