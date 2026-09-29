-- Platform phases: BYOK AI, content/media/social/ads, outreach sequences, campaigns, workflows, settings.

-- BYOK: the user's own provider key, AES-GCM encrypted with a server secret (never returned to the client;
-- only key_last4 is shown back).
CREATE TABLE ai_keys (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  provider TEXT NOT NULL CHECK (provider IN ('anthropic', 'openai')),
  key_enc TEXT NOT NULL,
  key_last4 TEXT NOT NULL,
  model TEXT NOT NULL,
  created_by TEXT REFERENCES users(id),
  created_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, provider)
);

CREATE TABLE ai_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
  content TEXT NOT NULL,
  ts TEXT NOT NULL
);
CREATE INDEX ix_ai_messages_ws ON ai_messages(workspace_id, user_id, id);

CREATE TABLE content_items (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  kind TEXT NOT NULL DEFAULT 'post',
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'ready', 'archived')),
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_content_ws ON content_items(workspace_id, updated_at);

-- Media library holds links to assets hosted elsewhere. Direct upload needs an R2 bucket binding that isn't provisioned.
CREATE TABLE media_assets (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  url TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'image' CHECK (kind IN ('image', 'video', 'document', 'other')),
  tags TEXT NOT NULL DEFAULT '',
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_media_ws ON media_assets(workspace_id, created_at);

-- Drafts/plans only: nothing is published to any network (needs each platform's developer approval).
CREATE TABLE social_posts (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  platform TEXT NOT NULL DEFAULT 'other',
  content TEXT NOT NULL DEFAULT '',
  scheduled_at TEXT,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'planned', 'archived')),
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_social_ws ON social_posts(workspace_id, created_at);

CREATE TABLE ad_drafts (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  platform TEXT NOT NULL DEFAULT 'other',
  name TEXT NOT NULL,
  headline TEXT NOT NULL DEFAULT '',
  copy TEXT NOT NULL DEFAULT '',
  audience TEXT NOT NULL DEFAULT '',
  budget_note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'planned', 'archived')),
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_ads_ws ON ad_drafts(workspace_id, created_at);

CREATE TABLE sequences (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'paused')),
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_sequences_ws ON sequences(workspace_id, created_at);

CREATE TABLE sequence_steps (
  id TEXT PRIMARY KEY,
  sequence_id TEXT NOT NULL REFERENCES sequences(id) ON DELETE CASCADE,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  delay_days INTEGER NOT NULL DEFAULT 0,        -- wait before this step (after enrollment / previous step)
  subject TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT ''
);
CREATE INDEX ix_steps_seq ON sequence_steps(sequence_id, position);

CREATE TABLE sequence_enrollments (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  sequence_id TEXT NOT NULL REFERENCES sequences(id) ON DELETE CASCADE,
  lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'stopped')),
  next_position INTEGER NOT NULL DEFAULT 0,     -- position of the next step to send
  next_run_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (sequence_id, lead_id)
);
CREATE INDEX ix_enroll_due ON sequence_enrollments(status, next_run_at);
CREATE INDEX ix_enroll_ws ON sequence_enrollments(workspace_id);

CREATE TABLE outreach_messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  sequence_id TEXT,
  channel TEXT NOT NULL DEFAULT 'email',
  to_addr TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'skipped')),
  error TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL
);
CREATE INDEX ix_outreach_ws ON outreach_messages(workspace_id, ts);
CREATE INDEX ix_outreach_lead ON outreach_messages(lead_id, ts);

CREATE TABLE campaigns (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  objective TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'paused', 'completed')),
  sequence_id TEXT REFERENCES sequences(id) ON DELETE SET NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_campaigns_ws ON campaigns(workspace_id, created_at);

CREATE TABLE workflows (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active')),
  trigger_kind TEXT NOT NULL DEFAULT 'manual' CHECK (trigger_kind IN ('manual', 'lead_created')),
  graph TEXT NOT NULL DEFAULT '{"nodes":[],"edges":[]}',
  created_by TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_workflows_ws ON workflows(workspace_id, created_at);

CREATE TABLE workflow_runs (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
  lead_id TEXT,
  status TEXT NOT NULL CHECK (status IN ('succeeded', 'failed')),
  log TEXT NOT NULL DEFAULT '[]',
  ts TEXT NOT NULL
);
CREATE INDEX ix_wfruns_wf ON workflow_runs(workflow_id, ts);

-- Brand + notification preferences (JSON blobs, validated in the route).
CREATE TABLE workspace_settings (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  brand TEXT NOT NULL DEFAULT '{}',
  notifications TEXT NOT NULL DEFAULT '{}',
  updated_at TEXT NOT NULL
);
