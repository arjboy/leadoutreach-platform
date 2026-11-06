create or replace function lo_is_active() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce((auth.jwt() ->> 'is_anonymous')::boolean, false) = false
     and exists (select 1 from lo_device d where d.user_id = auth.uid() and d.session_id = (auth.jwt() ->> 'session_id'));
$$;
create or replace function lo_claim_device(p_label text default '') returns void
language plpgsql security definer set search_path = public as $$
begin
  if auth.uid() is null or coalesce((auth.jwt() ->> 'is_anonymous')::boolean, false) then raise exception 'not authenticated'; end if;
  insert into lo_device(user_id, session_id, device_label, claimed_at)
  values (auth.uid(), coalesce(auth.jwt() ->> 'session_id', ''), left(coalesce(p_label, ''), 120), now())
  on conflict (user_id) do update set session_id = excluded.session_id, device_label = excluded.device_label, claimed_at = now();
end $$;
revoke execute on function lo_claim_device(text) from anon, public;
revoke execute on function lo_is_active() from anon, public;
grant execute on function lo_claim_device(text) to authenticated;
grant execute on function lo_is_active() to authenticated;
create policy lo_device_no_direct_access on lo_device for all to authenticated using (false) with check (false);
