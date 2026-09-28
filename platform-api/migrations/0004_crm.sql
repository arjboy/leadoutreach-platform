-- Phase 12: Leads + CRM. Workspace-scoped throughout; every access must be checked against
-- workspace_members (session user must be a member), never trust a workspace_id from the client alone.
-- No entitlement gating wired in yet on purpose (see 2026-09-29 note) -- resolveEntitlements() returns
-- nothing for a workspace with no active plan, and no plans exist yet. Wiring checkAndRecordUsage() into
-- lead creation is a follow-up once a real plan defines a 'leads' limit.

CREATE TABLE leads (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  phone_norm TEXT NOT NULL DEFAULT '',          -- digits only, for loose dedupe within a workspace
  email TEXT NOT NULL DEFAULT '',
  website TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  niche TEXT NOT NULL DEFAULT '',
  rating REAL,
  reviews INTEGER,
  source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'csv_import')),
  pipeline TEXT NOT NULL DEFAULT 'new'
    CHECK (pipeline IN ('new', 'contacted', 'replied', 'interested', 'qualified', 'meeting', 'proposal', 'won', 'lost')),
  deal_value INTEGER,                            -- smallest currency unit (e.g. paise/cents); NULL = not set
  notes TEXT NOT NULL DEFAULT '',
  created_by TEXT REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_leads_workspace_created ON leads(workspace_id, created_at);
CREATE INDEX ix_leads_workspace_pipeline ON leads(workspace_id, pipeline);
CREATE UNIQUE INDEX ux_leads_ws_phone ON leads(workspace_id, phone_norm) WHERE phone_norm != '';

CREATE TABLE lead_activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,                            -- 'created' | 'pipeline_changed' | 'note_added' | 'task_created' | 'task_done'
  detail TEXT NOT NULL DEFAULT '',
  actor_user_id TEXT REFERENCES users(id),
  ts TEXT NOT NULL
);
CREATE INDEX ix_lead_activity_lead ON lead_activity(lead_id, ts);

CREATE TABLE lead_tasks (
  id TEXT PRIMARY KEY,
  lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  due_at TEXT,
  done INTEGER NOT NULL DEFAULT 0,
  created_by TEXT REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE INDEX ix_lead_tasks_workspace_due ON lead_tasks(workspace_id, done, due_at);
CREATE INDEX ix_lead_tasks_lead ON lead_tasks(lead_id);
