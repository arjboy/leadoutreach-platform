-- LeadGen license server schema (Cloudflare D1 / SQLite)
CREATE TABLE licenses (
  id TEXT PRIMARY KEY,
  key_hash TEXT NOT NULL UNIQUE,
  key_hint TEXT NOT NULL,                 -- last group of the key (public checksum) for humans
  plan TEXT NOT NULL CHECK (plan IN ('week','year','lifetime')),
  status TEXT NOT NULL DEFAULT 'unused' CHECK (status IN ('unused','active','revoked','expired')),
  redeem_by INTEGER,
  created_at INTEGER NOT NULL,
  activated_at INTEGER,
  expires_at INTEGER,
  machine_hash TEXT,
  machine_parts_json TEXT,
  activation_count INTEGER NOT NULL DEFAULT 0,
  last_seen_at INTEGER,
  last_country TEXT,
  app_version TEXT,
  os TEXT,
  stats_opt_in INTEGER NOT NULL DEFAULT 0,
  usage_json TEXT,
  customer_name TEXT,
  customer_email TEXT,
  notes TEXT,
  batch_id TEXT,
  emailed_at INTEGER,
  emailed_to TEXT
);
CREATE INDEX idx_licenses_status ON licenses(status);
CREATE INDEX idx_licenses_created ON licenses(created_at DESC);
CREATE INDEX idx_licenses_last_seen ON licenses(last_seen_at);

CREATE TABLE devices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  license_id TEXT NOT NULL REFERENCES licenses(id),
  machine_hash TEXT NOT NULL,
  parts_json TEXT,
  first_seen INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  country TEXT,                           -- from cf-ipcountry only; no IP is stored
  app_version TEXT,
  os TEXT,
  released_at INTEGER                     -- set when an admin resets the device
);
CREATE INDEX idx_devices_license ON devices(license_id);
CREATE INDEX idx_devices_last_seen ON devices(last_seen);

CREATE TABLE usage_reports (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id INTEGER NOT NULL,
  license_id TEXT NOT NULL,
  ts INTEGER NOT NULL,
  launches_since_last INTEGER,
  active_days_30 INTEGER,
  leads_total INTEGER,
  leads_added_since_last INTEGER,
  messages_sent_since_last INTEGER,
  messages_failed_since_last INTEGER,
  projects_count INTEGER,
  whatsapp_accounts INTEGER,
  email_accounts INTEGER,
  os TEXT,
  app_version TEXT
);
CREATE INDEX idx_usage_reports_device_ts ON usage_reports(device_id, ts);
CREATE INDEX idx_usage_reports_ts ON usage_reports(ts);

CREATE TABLE usage_daily (
  day TEXT NOT NULL,                      -- YYYY-MM-DD (UTC)
  device_id INTEGER NOT NULL,
  license_id TEXT NOT NULL,
  heartbeats INTEGER NOT NULL DEFAULT 0,
  launches INTEGER NOT NULL DEFAULT 0,
  leads_added INTEGER NOT NULL DEFAULT 0,
  messages_sent INTEGER NOT NULL DEFAULT 0,
  messages_failed INTEGER NOT NULL DEFAULT 0,
  leads_total INTEGER NOT NULL DEFAULT 0,
  opted_in INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, device_id)
) WITHOUT ROWID;
CREATE INDEX idx_usage_daily_license ON usage_daily(license_id, day);

CREATE TABLE activation_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  license_id TEXT,
  ts INTEGER NOT NULL,
  event TEXT NOT NULL,                    -- activate | validate
  machine_hash TEXT,
  ip_hash TEXT,                           -- truncated HMAC of the IP, never the IP
  country TEXT,
  app_version TEXT,
  result TEXT NOT NULL                    -- ok | error code
);
CREATE INDEX idx_activation_log_license ON activation_log(license_id, ts DESC);
CREATE INDEX idx_activation_log_ts ON activation_log(ts DESC);

CREATE TABLE announcements (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  level TEXT NOT NULL DEFAULT 'info' CHECK (level IN ('info','warning','critical')),
  url TEXT,
  starts_at INTEGER NOT NULL,
  expires_at INTEGER,
  min_version TEXT,
  max_version TEXT,
  plan TEXT,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE releases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,   -- newest row is the current manifest
  latest_version TEXT NOT NULL,
  min_supported TEXT,
  download_url TEXT,
  notes TEXT,
  mandatory INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);

CREATE TABLE admin_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT,
  detail_json TEXT,
  ip_hash TEXT
);
CREATE INDEX idx_admin_audit_ts ON admin_audit(ts DESC);

CREATE TABLE email_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  license_id TEXT,
  to_email TEXT,
  mode TEXT NOT NULL,                     -- template | resend
  status TEXT NOT NULL,                   -- prepared | sent | failed
  error TEXT,
  subject TEXT
);
CREATE INDEX idx_email_log_ts ON email_log(ts DESC);

CREATE TABLE rate_limits (
  bucket TEXT PRIMARY KEY,
  window INTEGER NOT NULL,
  count INTEGER NOT NULL,
  expires_at INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
