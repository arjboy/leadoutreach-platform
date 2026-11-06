-- Email + password registration that does not depend on Supabase's (rate-limited) confirmation mailer.
-- NOTE: accounts created here are marked confirmed without proving mailbox ownership.
create table if not exists lo_register_log (
  id bigint generated always as identity primary key,
  ip text not null,
  created_at timestamptz not null default now()
);
create index if not exists ix_lo_register_log on lo_register_log(ip, created_at desc);
alter table lo_register_log enable row level security;   -- no policies: only lo_register touches it

create or replace function lo_register(p_email text, p_password text) returns void
language plpgsql security definer set search_path = public, extensions as $$
declare
  v_email text := lower(btrim(coalesce(p_email, '')));
  v_id uuid := gen_random_uuid();
  v_ip text;
begin
  if v_email !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' or length(v_email) > 254 then raise exception 'invalid_email'; end if;
  if length(coalesce(p_password, '')) < 8 or octet_length(p_password) > 72 then raise exception 'weak_password'; end if;

  -- crude abuse brake: at most 5 sign-ups per client IP per hour
  v_ip := coalesce(split_part(coalesce(current_setting('request.headers', true)::json ->> 'x-forwarded-for', ''), ',', 1), '');
  if v_ip <> '' then
    if (select count(*) from lo_register_log where ip = v_ip and created_at > now() - interval '1 hour') >= 5 then raise exception 'rate_limited'; end if;
    insert into lo_register_log(ip) values (v_ip);
  end if;

  if exists (select 1 from auth.users where lower(email) = v_email) then raise exception 'already_registered'; end if;

  insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
    confirmation_token, recovery_token, email_change_token_new, email_change)
  values ('00000000-0000-0000-0000-000000000000', v_id, 'authenticated', 'authenticated', v_email,
    crypt(p_password, gen_salt('bf')), now(),
    '{"provider":"email","providers":["email"]}'::jsonb, '{}'::jsonb, now(), now(), '', '', '', '');

  insert into auth.identities (provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
  values (v_id::text, v_id, jsonb_build_object('sub', v_id::text, 'email', v_email, 'email_verified', true, 'phone_verified', false), 'email', now(), now(), now());
end $$;

revoke execute on function lo_register(text, text) from public;
grant execute on function lo_register(text, text) to anon, authenticated;
