-- JobRadar schema for Supabase (Postgres 15+).
-- Run once in the Supabase SQL editor. Safe to re-run: objects are created if missing.
--
-- Access model
--   * jobs, skills: readable by any signed-in user (shared catalogue)
--   * profiles, skill_results, matches, applications, application_events: owner-only (RLS)
--   * The daily pipeline connects with the database URL (postgres role) and bypasses RLS.
--   * Gmail Apps Script calls ingest_email_event() with a per-user token; it never sees other users' rows.

create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------- profiles
create table if not exists public.profiles (
  id                 uuid primary key references auth.users(id) on delete cascade,
  email              text not null,
  display_name       text,
  home_country       text not null default 'KE',          -- ISO 3166-1 alpha-2
  open_to_relocation boolean not null default true,
  target_titles      text[] not null default array['machine learning engineer','ml engineer','ai engineer',
                                                    'applied scientist','research engineer','data scientist'],
  seniority          text not null default 'mid'
                     check (seniority in ('intern','junior','mid','senior','staff','principal')),
  domains            text[] not null default '{}',          -- e.g. {health, climate, llms}
  employment_prefs   jsonb not null default
                     '{"full_time":1.0,"contract":0.85,"temporary":0.7,"part_time":0.4,"internship":0.0,"unknown":0.9}',
  min_fit            int not null default 55 check (min_fit between 0 and 100),
  digest_enabled     boolean not null default true,
  last_digest_at     timestamptz,
  created_at         timestamptz not null default now()
);

create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email) values (new.id, new.email)
  on conflict (id) do nothing;
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------------------------------------------------------------- skills
create table if not exists public.skills (
  id        text primary key,               -- e.g. 'pytorch'
  name      text not null,
  category  text not null
);

create table if not exists public.skill_results (
  id           bigint generated always as identity primary key,
  user_id      uuid not null references public.profiles(id) on delete cascade,
  skill_id     text not null references public.skills(id),
  proficiency  real not null check (proficiency between 0 and 1),
  method       text not null check (method in ('test','evidence')),
  n_questions  int,
  evidence     text,                        -- link / description for method = 'evidence'
  taken_at     timestamptz not null default now()
);
create index if not exists skill_results_user_skill on public.skill_results (user_id, skill_id, taken_at desc);

-- Evidence can't claim more than "working proficiency"; only a test can show expert level.
create or replace function public.cap_evidence() returns trigger language plpgsql as $$
begin
  if new.method = 'evidence' then new.proficiency := least(new.proficiency, 0.7); end if;
  return new;
end $$;
drop trigger if exists cap_evidence on public.skill_results;
create trigger cap_evidence before insert or update on public.skill_results
  for each row execute function public.cap_evidence();

-- ---------------------------------------------------------------- jobs (shared)
create table if not exists public.jobs (
  id                text primary key,       -- dedup key: hash(company|title|location)
  source            text not null,
  source_id         text,
  company           text not null,
  title             text not null,
  location_raw      text,
  url               text not null,
  description       text,
  workplace         text,                   -- remote | hybrid | onsite | unknown
  employment_type   text,                   -- full_time | contract | part_time | internship | temporary | unknown
  posted_at         timestamptz,
  first_seen        timestamptz not null default now(),
  last_seen         timestamptz not null default now(),
  active            boolean not null default true,
  -- filled by the classifier
  eligibility       text,                   -- worldwide | regions | onsite | unknown
  eligible_regions  text[],                 -- for 'regions': ISO codes or region names (Africa, EMEA, Europe…)
  visa_sponsorship  boolean,                -- true / false (explicitly none) / null (not mentioned)
  job_country       text,
  eligibility_quote text,
  must_have         text[],
  nice_to_have      text[],
  required_levels   jsonb,                  -- {"pytorch":0.9,...}
  seniority         text,
  job_domains       text[],
  other_requirements text[],
  extracted_by      text,                   -- model name or 'heuristic'
  extracted_at      timestamptz
);
create index if not exists jobs_first_seen on public.jobs (first_seen desc);

-- ---------------------------------------------------------------- matches
create table if not exists public.matches (
  user_id     uuid not null references public.profiles(id) on delete cascade,
  job_id      text not null references public.jobs(id) on delete cascade,
  fit         int not null,
  breakdown   jsonb not null,
  status      text not null default 'new' check (status in ('new','seen','shortlisted','dismissed','applied')),
  created_at  timestamptz not null default now(),
  scored_at   timestamptz not null default now(),
  notified_at timestamptz,
  primary key (user_id, job_id)
);

-- ---------------------------------------------------------------- applications
create table if not exists public.applications (
  id                 uuid primary key default gen_random_uuid(),
  user_id            uuid not null default auth.uid() references public.profiles(id) on delete cascade,
  job_id             text references public.jobs(id) on delete set null,
  company            text not null,
  title              text not null,
  url                text,
  stage              text not null default 'applied'
                     check (stage in ('shortlisted','applied','screen','assessment','interview',
                                      'final','offer','accepted','rejected','ghosted','withdrawn')),
  rejected_at_stage  text,
  fit_at_apply       int,
  applied_at         date default current_date,
  last_activity_at   timestamptz not null default now(),
  cv_version         text,
  cover_letter       text,
  contacts           text,
  notes              text,
  posting_snapshot   text,                  -- listings vanish; keep the text you applied to
  created_at         timestamptz not null default now()
);
create index if not exists applications_user on public.applications (user_id, stage);

create table if not exists public.application_events (
  id              bigint generated always as identity primary key,
  application_id  uuid references public.applications(id) on delete cascade,
  user_id         uuid not null references public.profiles(id) on delete cascade,
  kind            text not null check (kind in ('created','stage_change','email','note')),
  from_stage      text,
  to_stage        text,
  detail          text,
  source          text not null default 'manual' check (source in ('manual','gmail','pipeline')),
  created_at      timestamptz not null default now()
);
create index if not exists app_events_user on public.application_events (user_id, created_at desc);

-- Every stage change is logged, and a rejection remembers how far you got.
create or replace function public.track_stage() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' then
    insert into application_events (application_id, user_id, kind, to_stage, source)
    values (new.id, new.user_id, 'created', new.stage, coalesce(nullif(current_setting('jobradar.source', true), ''), 'manual'));
    return new;
  end if;
  if new.stage is distinct from old.stage then
    if new.stage = 'rejected' and new.rejected_at_stage is null then
      new.rejected_at_stage := old.stage;
    end if;
    new.last_activity_at := now();
    insert into application_events (application_id, user_id, kind, from_stage, to_stage, source)
    values (new.id, new.user_id, 'stage_change', old.stage, new.stage,
            coalesce(nullif(current_setting('jobradar.source', true), ''), 'manual'));
  end if;
  return new;
end $$;

drop trigger if exists track_stage_ins on public.applications;
drop trigger if exists track_stage_upd on public.applications;
create trigger track_stage_ins after insert on public.applications
  for each row execute function public.track_stage();
create trigger track_stage_upd before update on public.applications
  for each row execute function public.track_stage();

-- Applying from a match marks the match.
create or replace function public.mark_match_applied() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.job_id is not null then
    update matches set status = 'applied' where user_id = new.user_id and job_id = new.job_id;
  end if;
  return new;
end $$;
drop trigger if exists mark_match_applied on public.applications;
create trigger mark_match_applied after insert on public.applications
  for each row execute function public.mark_match_applied();

-- ---------------------------------------------------------------- Gmail ingest
-- Token hashes live in their own table with RLS on and no policies: no client can read or write it.
create table if not exists public.ingest_tokens (
  user_id     uuid primary key references public.profiles(id) on delete cascade,
  token_hash  text not null unique,
  created_at  timestamptz not null default now()
);
alter table public.ingest_tokens enable row level security;

-- The site calls rotate_ingest_token() and shows the token once; the user pastes it into their Apps Script.
create or replace function public.rotate_ingest_token() returns text
language plpgsql security definer set search_path = public, extensions as $$
declare tok text := encode(extensions.gen_random_bytes(24), 'hex');
begin
  if auth.uid() is null then raise exception 'not signed in'; end if;
  insert into ingest_tokens (user_id, token_hash)
  values (auth.uid(), encode(extensions.digest(tok, 'sha256'), 'hex'))
  on conflict (user_id) do update set token_hash = excluded.token_hash, created_at = now();
  return tok;
end $$;

-- p_kind: rejection | interview | assessment | offer | screen | other
-- Matches the email to the user's most recently active open application at that company.
create or replace function public.ingest_email_event(
  p_token text, p_company_hint text, p_from text, p_subject text, p_kind text, p_received_at timestamptz)
returns jsonb
language plpgsql security definer set search_path = public, extensions as $$
declare
  uid uuid;
  app record;
  new_stage text;
  hint text := lower(coalesce(p_company_hint, ''));
  sender text := lower(coalesce(p_from, ''));
  subj text := lower(coalesce(p_subject, ''));
begin
  select user_id into uid from ingest_tokens
   where token_hash = encode(extensions.digest(p_token, 'sha256'), 'hex');
  if uid is null then raise exception 'invalid token'; end if;

  -- Same email processed twice? Skip.
  if exists (select 1 from application_events
              where user_id = uid and kind = 'email' and detail = p_from || ' | ' || p_subject) then
    return jsonb_build_object('status', 'duplicate');
  end if;

  select a.* into app from applications a
   where a.user_id = uid
     and a.stage not in ('rejected','accepted','withdrawn')
     and (  (hint <> '' and position(lower(a.company) in hint) > 0)        -- "Initech Talent Team" contains "Initech"
         or position(regexp_replace(lower(a.company), '[^a-z0-9]', '', 'g') in regexp_replace(sender, '[^a-z0-9@.]', '', 'g')) > 0
         or position(lower(a.company) in subj) > 0 )
   order by a.last_activity_at desc
   limit 1;

  if app.id is null then
    insert into application_events (user_id, kind, detail, source)
    values (uid, 'email', p_from || ' | ' || p_subject, 'gmail');
    return jsonb_build_object('status', 'unmatched');
  end if;

  new_stage := case p_kind
    when 'rejection'  then 'rejected'
    when 'offer'      then 'offer'
    when 'interview'  then case when app.stage in ('interview','final') then 'final' else 'interview' end
    when 'assessment' then case when app.stage in ('applied','screen','shortlisted') then 'assessment' else app.stage end
    when 'screen'     then case when app.stage in ('applied','shortlisted','ghosted') then 'screen' else app.stage end
    else app.stage end;

  insert into application_events (application_id, user_id, kind, detail, source)
  values (app.id, uid, 'email', p_from || ' | ' || p_subject, 'gmail');

  perform set_config('jobradar.source', 'gmail', true);
  update applications
     set stage = new_stage,
         last_activity_at = greatest(last_activity_at, coalesce(p_received_at, now()))
   where id = app.id;

  return jsonb_build_object('status', 'matched', 'company', app.company, 'from', app.stage, 'to', new_stage);
end $$;

revoke all on function public.ingest_email_event(text,text,text,text,text,timestamptz) from public;
grant execute on function public.ingest_email_event(text,text,text,text,text,timestamptz) to anon, authenticated;
revoke all on function public.rotate_ingest_token() from public, anon;
grant execute on function public.rotate_ingest_token() to authenticated;

-- ---------------------------------------------------------------- row-level security
alter table public.profiles           enable row level security;
alter table public.skills             enable row level security;
alter table public.skill_results      enable row level security;
alter table public.jobs               enable row level security;
alter table public.matches            enable row level security;
alter table public.applications       enable row level security;
alter table public.application_events enable row level security;

drop policy if exists "own profile" on public.profiles;
create policy "own profile" on public.profiles for all to authenticated
  using (id = auth.uid()) with check (id = auth.uid());

drop policy if exists "read skills" on public.skills;
create policy "read skills" on public.skills for select to authenticated using (true);

drop policy if exists "read jobs" on public.jobs;
create policy "read jobs" on public.jobs for select to authenticated using (true);

drop policy if exists "own skill results" on public.skill_results;
create policy "own skill results" on public.skill_results for all to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());

drop policy if exists "own matches" on public.matches;
create policy "own matches" on public.matches for select to authenticated using (user_id = auth.uid());
drop policy if exists "update own matches" on public.matches;
create policy "update own matches" on public.matches for update to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());

drop policy if exists "own applications" on public.applications;
create policy "own applications" on public.applications for all to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());

drop policy if exists "own events" on public.application_events;
create policy "own events" on public.application_events for select to authenticated using (user_id = auth.uid());
drop policy if exists "add own notes" on public.application_events;
create policy "add own notes" on public.application_events for insert to authenticated
  with check (user_id = auth.uid() and kind = 'note');
