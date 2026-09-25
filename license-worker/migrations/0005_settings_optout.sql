-- Server-side settings (e.g. check_interval_seconds) and the service-notice e-mail opt-out list.
CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE email_optout (
  email TEXT PRIMARY KEY,               -- lower-cased
  ts INTEGER NOT NULL,
  reason TEXT
);
