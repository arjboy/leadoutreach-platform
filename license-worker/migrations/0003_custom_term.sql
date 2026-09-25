-- Custom-term keys: plan 'custom' with a per-key term (seconds) chosen at generation.
-- SQLite cannot alter a CHECK constraint, so the licenses table is rebuilt (data preserved).
PRAGMA defer_foreign_keys = on;

-- devices is the only table with a foreign key to licenses: park its rows so the parent can be replaced cleanly.
CREATE TABLE devices_bak AS SELECT * FROM devices;
DELETE FROM devices;

CREATE TABLE licenses_new (
  id TEXT PRIMARY KEY,
  key_hash TEXT NOT NULL UNIQUE,
  key_hint TEXT NOT NULL,
  plan TEXT NOT NULL CHECK (plan IN ('week','year','lifetime','custom')),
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
  emailed_to TEXT,
  transfers_remaining INTEGER NOT NULL DEFAULT 1,
  transfers_used INTEGER NOT NULL DEFAULT 0,
  term_seconds INTEGER                    -- only for plan 'custom'
);
INSERT INTO licenses_new (id, key_hash, key_hint, plan, status, redeem_by, created_at, activated_at, expires_at,
  machine_hash, machine_parts_json, activation_count, last_seen_at, last_country, app_version, os, stats_opt_in,
  usage_json, customer_name, customer_email, notes, batch_id, emailed_at, emailed_to, transfers_remaining, transfers_used)
SELECT id, key_hash, key_hint, plan, status, redeem_by, created_at, activated_at, expires_at,
  machine_hash, machine_parts_json, activation_count, last_seen_at, last_country, app_version, os, stats_opt_in,
  usage_json, customer_name, customer_email, notes, batch_id, emailed_at, emailed_to, transfers_remaining, transfers_used
FROM licenses;
DROP TABLE licenses;
ALTER TABLE licenses_new RENAME TO licenses;
CREATE INDEX idx_licenses_status ON licenses(status);
CREATE INDEX idx_licenses_created ON licenses(created_at DESC);
CREATE INDEX idx_licenses_last_seen ON licenses(last_seen_at);
INSERT INTO devices SELECT * FROM devices_bak;
DROP TABLE devices_bak;
