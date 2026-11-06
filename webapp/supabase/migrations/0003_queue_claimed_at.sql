alter table lo_queue add column if not exists claimed_at timestamptz;
