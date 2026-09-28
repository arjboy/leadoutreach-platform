-- Phase 6: generic, admin-configurable plans/features/usage limits for the web platform.
-- Deliberately NOT the fixed-tuple pattern license-worker's entitlements.ts uses (LIMIT_KEYS/FEATURE_KEYS as a
-- hardcoded list): the owner wants admins able to create new features and usage metrics without a code change,
-- so features/usage_metrics are rows, not enum values. No plans are seeded here -- pricing/plan design is a
-- decision the owner makes later from the admin panel.

ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin', 'super_admin'));

CREATE TABLE features (
  key TEXT PRIMARY KEY,                        -- e.g. 'ai_assistant', 'crm', 'social_publishing'
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1,            -- inactive = hidden from new plan editing, existing grants still honored
  created_at TEXT NOT NULL
);

CREATE TABLE usage_metrics (
  key TEXT PRIMARY KEY,                         -- e.g. 'leads', 'ai_requests', 'emails', 'storage_mb'
  title TEXT NOT NULL,
  unit TEXT NOT NULL DEFAULT '',                -- display only, e.g. 'requests', 'MB'
  reset_period TEXT NOT NULL DEFAULT 'month' CHECK (reset_period IN ('day', 'month', 'never')),
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE plans (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  price_display TEXT,                           -- free text (e.g. "$29/mo"); NULL = "Contact us" on the public page
  billing_period TEXT NOT NULL DEFAULT 'month' CHECK (billing_period IN ('month', 'year', 'lifetime', 'custom')),
  trial_days INTEGER NOT NULL DEFAULT 0,
  visible INTEGER NOT NULL DEFAULT 1,            -- shown on the public pricing page
  active INTEGER NOT NULL DEFAULT 1,             -- can be assigned to new subscriptions
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE plan_features (
  plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  feature_key TEXT NOT NULL REFERENCES features(key) ON DELETE CASCADE,
  enabled INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (plan_id, feature_key)
);

CREATE TABLE plan_limits (
  plan_id TEXT NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
  metric_key TEXT NOT NULL REFERENCES usage_metrics(key) ON DELETE CASCADE,
  limit_value INTEGER,                          -- NULL = unlimited, 0 = blocked
  PRIMARY KEY (plan_id, metric_key)
);

-- One row per workspace once it has ever had a plan decision made (including "no plan").
CREATE TABLE workspace_subscriptions (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  plan_id TEXT REFERENCES plans(id),            -- NULL = no plan assigned
  status TEXT NOT NULL DEFAULT 'none' CHECK (status IN ('none', 'trial', 'active', 'past_due', 'cancelled', 'expired')),
  trial_ends_at TEXT,
  current_period_end TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Per-workspace exceptions (section 61 of the spec: "inherit plan / custom limit / unlimited / disabled")
-- without editing the plan itself.
CREATE TABLE workspace_feature_overrides (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  feature_key TEXT NOT NULL REFERENCES features(key) ON DELETE CASCADE,
  enabled INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, feature_key)
);

CREATE TABLE workspace_limit_overrides (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  metric_key TEXT NOT NULL REFERENCES usage_metrics(key) ON DELETE CASCADE,
  limit_value INTEGER,                          -- NULL = unlimited override
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, metric_key)
);

CREATE TABLE usage_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  metric_key TEXT NOT NULL,
  amount INTEGER NOT NULL DEFAULT 1,
  ts TEXT NOT NULL
);
CREATE INDEX ix_usage_events_ws_metric_ts ON usage_events(workspace_id, metric_key, ts);

CREATE TABLE admin_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_user_id TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL
);
CREATE INDEX ix_admin_audit_ts ON admin_audit(ts);
