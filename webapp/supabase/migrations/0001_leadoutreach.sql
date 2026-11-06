-- LeadOutreach web: schema. All tables are prefixed lo_ and row-locked to the owner AND to the active device.
-- Single-device login: lo_device holds the one Supabase session_id allowed to read/write. Signing in on another
-- device calls lo_claim_device(), which replaces it; the old device's session then fails every RLS check.

create table if not exists lo_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  display_name text not null default '',
  signature text not null default '',
  country_code text not null default '91',
  theme text not null default 'system',
  onboarded boolean not null default false,
  created_at timestamptz not null default now()
);

create table if not exists lo_device (
  user_id uuid primary key references auth.users(id) on delete cascade,
  session_id text not null,
  device_label text not null default '',
  claimed_at timestamptz not null default now()
);

create or replace function lo_is_active() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from lo_device d where d.user_id = auth.uid() and d.session_id = (auth.jwt() ->> 'session_id'));
$$;

create or replace function lo_claim_device(p_label text default '') returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null then raise exception 'not authenticated'; end if;
  insert into lo_device(user_id, session_id, device_label, claimed_at)
  values (auth.uid(), coalesce(auth.jwt() ->> 'session_id', ''), left(coalesce(p_label, ''), 120), now())
  on conflict (user_id) do update set session_id = excluded.session_id, device_label = excluded.device_label, claimed_at = now();
end $$;

create table if not exists lo_projects (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  name text not null,
  created_at timestamptz not null default now(),
  unique (user_id, name)
);

create table if not exists lo_leads (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  project_id bigint references lo_projects(id) on delete cascade,
  place_url text,
  name text not null default '',
  phone text not null default '',
  phone_norm text not null default '',
  email text not null default '',
  website text not null default '',
  instagram text not null default '',
  address text not null default '',
  city text not null default '',
  niche text not null default '',
  rating numeric,
  reviews integer,
  score text not null default 'Medium' check (score in ('High','Medium','Low')),
  pipeline text not null default 'New' check (pipeline in ('New','Contacted','Replied','Won','Lost')),
  status text not null default 'new' check (status in ('new','queued','sent','replied','optout','bad')),
  tags text not null default '',
  notes text not null default '',
  source text not null default '',
  consent text not null default '',
  wa_verified boolean,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  last_contacted timestamptz
);
create unique index if not exists ux_lo_leads_phone on lo_leads(user_id, coalesce(project_id, 0), phone_norm) where phone_norm <> '';
create unique index if not exists ux_lo_leads_place on lo_leads(user_id, coalesce(project_id, 0), place_url) where place_url is not null;
create index if not exists ix_lo_leads_user_proj on lo_leads(user_id, project_id, created_at desc);
create index if not exists ix_lo_leads_pipeline on lo_leads(user_id, pipeline);
create index if not exists ix_lo_leads_score on lo_leads(user_id, score);

create table if not exists lo_activity (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  lead_id bigint references lo_leads(id) on delete cascade,
  ts timestamptz not null default now(),
  kind text not null,
  detail text not null default ''
);
create index if not exists ix_lo_activity_lead on lo_activity(lead_id, ts desc);

create table if not exists lo_templates (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  name text not null,
  channel text not null check (channel in ('whatsapp','email')),
  subject text not null default '',
  body text not null default '',
  created_at timestamptz not null default now()
);

create table if not exists lo_suppression (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  phone_norm text not null default '',
  email text not null default '',
  reason text not null default '',
  added_at timestamptz not null default now()
);
create index if not exists ix_lo_supp_user on lo_suppression(user_id);

create table if not exists lo_searches (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  project_id bigint references lo_projects(id) on delete cascade,
  niche text not null,
  city text not null,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  found integer not null default 0,
  new_count integer not null default 0,
  status text not null default 'running'
);

create table if not exists lo_campaigns (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  project_id bigint references lo_projects(id) on delete cascade,
  name text not null,
  channel text not null check (channel in ('whatsapp','email')),
  template_id bigint references lo_templates(id) on delete set null,
  status text not null default 'draft',
  created_at timestamptz not null default now()
);

create table if not exists lo_accounts (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  channel text not null check (channel in ('whatsapp','email')),
  label text not null,
  address text not null default '',
  config jsonb not null default '{}'::jsonb,   -- non-secret (host, port, user, engine url ...)
  secret text not null default '',             -- AES-GCM ciphertext written by the server only
  daily_cap integer not null default 40,
  is_default boolean not null default false,
  status text not null default 'ready',
  created_at timestamptz not null default now()
);

create table if not exists lo_queue (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  lead_id bigint not null references lo_leads(id) on delete cascade,
  campaign_id bigint references lo_campaigns(id) on delete set null,
  channel text not null check (channel in ('whatsapp','email')),
  account_id bigint references lo_accounts(id) on delete set null,
  template_id bigint references lo_templates(id) on delete set null,
  subject text not null default '',
  body text not null default '',
  scheduled_at timestamptz not null default now(),
  status text not null default 'pending' check (status in ('pending','sending','sent','failed','skipped','needs_review')),
  error text not null default '',
  attempt_id text,
  sent_at timestamptz
);
create index if not exists ix_lo_queue_status on lo_queue(user_id, status, scheduled_at);

create table if not exists lo_history (
  id bigint generated always as identity primary key,
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  lead_id bigint references lo_leads(id) on delete set null,
  queue_id bigint unique references lo_queue(id) on delete set null,   -- one history row per queue item: never double-send
  channel text not null,
  account_id bigint references lo_accounts(id) on delete set null,
  target text not null,
  ts timestamptz not null default now(),
  outcome text not null default 'sent'
);
create index if not exists ix_lo_hist_target on lo_history(user_id, target, ts desc);
create index if not exists ix_lo_hist_day on lo_history(user_id, channel, account_id, ts desc);

create table if not exists lo_settings (
  user_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  key text not null,
  value text not null default '',
  primary key (user_id, key)
);

-- RLS: owner AND active device, on every table.
do $$
declare t text;
begin
  foreach t in array array['lo_projects','lo_leads','lo_activity','lo_templates','lo_suppression','lo_searches','lo_campaigns','lo_accounts','lo_queue','lo_history','lo_settings'] loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists %I on %I', t || '_owner_active', t);
    execute format('create policy %I on %I for all to authenticated using (user_id = auth.uid() and lo_is_active()) with check (user_id = auth.uid() and lo_is_active())', t || '_owner_active', t);
  end loop;
end $$;

alter table lo_profiles enable row level security;
drop policy if exists lo_profiles_owner on lo_profiles;
create policy lo_profiles_owner on lo_profiles for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

alter table lo_device enable row level security;   -- no policies: only the security-definer functions touch it

revoke all on function lo_claim_device(text) from public;
revoke all on function lo_is_active() from public;
grant execute on function lo_claim_device(text) to authenticated;
grant execute on function lo_is_active() to authenticated;
