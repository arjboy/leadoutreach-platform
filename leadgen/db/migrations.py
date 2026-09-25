from .connection import Database

_V1 = """
CREATE TABLE leads (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  place_url TEXT,
  name TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  phone_norm TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  website TEXT NOT NULL DEFAULT '',
  instagram TEXT NOT NULL DEFAULT '',
  address TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  niche TEXT NOT NULL DEFAULT '',
  rating REAL,
  reviews INTEGER,
  score TEXT NOT NULL DEFAULT 'Medium' CHECK (score IN ('High','Medium','Low')),
  pipeline TEXT NOT NULL DEFAULT 'New' CHECK (pipeline IN ('New','Contacted','Replied','Won','Lost')),
  status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new','queued','sent','replied','optout','bad')),
  tags TEXT NOT NULL DEFAULT '',
  notes TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT '',
  consent TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_contacted TEXT
);
CREATE UNIQUE INDEX ux_leads_phone_norm ON leads(phone_norm) WHERE phone_norm != '';
CREATE UNIQUE INDEX ux_leads_place_url ON leads(place_url) WHERE place_url IS NOT NULL;
CREATE INDEX ix_leads_score ON leads(score);
CREATE INDEX ix_leads_pipeline ON leads(pipeline);
CREATE INDEX ix_leads_status ON leads(status);
CREATE INDEX ix_leads_city ON leads(city);
CREATE INDEX ix_leads_niche ON leads(niche);
CREATE INDEX ix_leads_created_at ON leads(created_at);
CREATE INDEX ix_leads_name_city ON leads(name, city);

CREATE TABLE activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX ix_activity_lead ON activity(lead_id, ts);

CREATE TABLE templates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  subject TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT ''
);

CREATE TABLE suppression (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  phone_norm TEXT NOT NULL DEFAULT '',
  email TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL
);
CREATE INDEX ix_suppression_phone ON suppression(phone_norm);
CREATE INDEX ix_suppression_email ON suppression(email);

CREATE TABLE searches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  niche TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL,
  finished_at TEXT,
  found INTEGER NOT NULL DEFAULT 0,
  new_count INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'running'
);

CREATE TABLE campaigns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  template_id INTEGER REFERENCES templates(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft'
);

CREATE TABLE outreach_queue (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  template_id INTEGER REFERENCES templates(id) ON DELETE SET NULL,
  body TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '',
  scheduled_at TEXT,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','failed','skipped')),
  error TEXT NOT NULL DEFAULT '',
  sent_at TEXT,
  campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL
);
CREATE INDEX ix_queue_status ON outreach_queue(status, scheduled_at);
CREATE INDEX ix_queue_lead ON outreach_queue(lead_id);
CREATE INDEX ix_queue_campaign ON outreach_queue(campaign_id);

CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE saved_views (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  filters_json TEXT NOT NULL DEFAULT '{}'
);
"""

# Fixed palette for project colours (auto-assigned in order; the first one is used for the migrated "General").
PROJECT_PALETTE: tuple[str, ...] = (
    "#6366F1", "#10B981", "#F59E0B", "#EF4444", "#3B82F6", "#EC4899", "#14B8A6", "#8B5CF6", "#F97316", "#84CC16",
)

# v2: projects. Dedupe becomes per project; the global unique indexes are replaced by per-project ones. The
# COALESCE(project_id, 0) makes NULL project ids collide with each other instead of slipping through.
_V2 = f"""
CREATE TABLE projects (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  client TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  color TEXT NOT NULL DEFAULT '{PROJECT_PALETTE[0]}',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_projects_name ON projects(name COLLATE NOCASE);

ALTER TABLE leads ADD COLUMN project_id INTEGER REFERENCES projects(id);
ALTER TABLE searches ADD COLUMN project_id INTEGER REFERENCES projects(id);
ALTER TABLE campaigns ADD COLUMN project_id INTEGER REFERENCES projects(id);

DROP INDEX ux_leads_phone_norm;
DROP INDEX ux_leads_place_url;
CREATE UNIQUE INDEX ux_leads_proj_phone_norm ON leads(COALESCE(project_id, 0), phone_norm) WHERE phone_norm != '';
CREATE UNIQUE INDEX ux_leads_proj_place_url ON leads(COALESCE(project_id, 0), place_url) WHERE place_url IS NOT NULL;
CREATE INDEX ix_leads_project ON leads(project_id);
CREATE INDEX ix_leads_proj_score ON leads(project_id, score);
CREATE INDEX ix_leads_proj_pipeline ON leads(project_id, pipeline);
CREATE INDEX ix_leads_proj_created ON leads(project_id, created_at);
CREATE INDEX ix_leads_proj_name_city ON leads(project_id, name, city);
CREATE INDEX ix_searches_project ON searches(project_id);
CREATE INDEX ix_campaigns_project ON campaigns(project_id);

INSERT INTO projects(name, client, description, color, status, created_at)
  SELECT 'General', '', 'Leads that existed before projects were introduced.', '{PROJECT_PALETTE[0]}', 'active',
         datetime('now')
  WHERE EXISTS (SELECT 1 FROM leads);
UPDATE leads SET project_id = (SELECT id FROM projects WHERE name = 'General' COLLATE NOCASE)
  WHERE EXISTS (SELECT 1 FROM projects);
UPDATE searches SET project_id = (SELECT id FROM projects WHERE name = 'General' COLLATE NOCASE)
  WHERE EXISTS (SELECT 1 FROM projects);
UPDATE campaigns SET project_id = (SELECT id FROM projects WHERE name = 'General' COLLATE NOCASE)
  WHERE EXISTS (SELECT 1 FROM projects);
"""

_V3 = """
CREATE TABLE whatsapp_accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '',
  jid TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'logged_out',
  daily_cap INTEGER,
  created_at TEXT NOT NULL,
  last_connected TEXT
);
"""


# v4 (Milestone O - outreach hardening): durable send markers + 'needs_review', contact history, WhatsApp
# verification flags, schedules. SQLite cannot alter a CHECK constraint, so outreach_queue is rebuilt.
_V4 = """
CREATE TABLE outreach_queue_v4 (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  template_id INTEGER REFERENCES templates(id) ON DELETE SET NULL,
  body TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '',
  scheduled_at TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','sending','sent','failed','skipped','needs_review')),
  error TEXT NOT NULL DEFAULT '',
  sent_at TEXT,
  campaign_id INTEGER REFERENCES campaigns(id) ON DELETE SET NULL,
  attempt_id TEXT NOT NULL DEFAULT '',
  attempts INTEGER NOT NULL DEFAULT 0,
  account_id TEXT NOT NULL DEFAULT '',
  error_code TEXT NOT NULL DEFAULT '',
  override_history INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT ''
);
INSERT INTO outreach_queue_v4(id, lead_id, channel, template_id, body, subject, scheduled_at, status, error, sent_at,
                              campaign_id, attempts, created_at, updated_at)
  SELECT id, lead_id, channel, template_id, body, subject, scheduled_at, status, error, sent_at, campaign_id,
         CASE WHEN status IN ('sent','failed','sending') THEN 1 ELSE 0 END,
         COALESCE(sent_at, datetime('now')), COALESCE(sent_at, datetime('now'))
  FROM outreach_queue;
DROP TABLE outreach_queue;
ALTER TABLE outreach_queue_v4 RENAME TO outreach_queue;
CREATE INDEX ix_queue_status ON outreach_queue(status, scheduled_at);
CREATE INDEX ix_queue_lead ON outreach_queue(lead_id);
CREATE INDEX ix_queue_campaign ON outreach_queue(campaign_id);
CREATE INDEX ix_queue_account ON outreach_queue(account_id, status);

-- One row per real send attempt, keyed by WHO was contacted (phone / email), not by lead row: the same business
-- can exist in several projects, and a deleted lead must not become "fresh" again.
CREATE TABLE contact_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  lead_id INTEGER,
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  target TEXT NOT NULL,
  account_id TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('sent','failed','needs_review')),
  queue_id INTEGER,
  campaign_id INTEGER,
  project_id INTEGER,
  error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX ix_hist_target ON contact_history(target, ts);
CREATE INDEX ix_hist_lead ON contact_history(lead_id);
CREATE INDEX ix_hist_account_day ON contact_history(channel, account_id, ts);
CREATE UNIQUE INDEX ux_hist_queue ON contact_history(queue_id) WHERE queue_id IS NOT NULL;
INSERT INTO contact_history(lead_id, channel, target, account_id, ts, result, queue_id, campaign_id, project_id)
  SELECT q.lead_id, q.channel,
         CASE WHEN q.channel = 'whatsapp' THEN l.phone_norm ELSE lower(trim(l.email)) END,
         '', COALESCE(q.sent_at, datetime('now')), 'sent', q.id, q.campaign_id, l.project_id
  FROM outreach_queue q JOIN leads l ON l.id = q.lead_id
  WHERE q.status = 'sent'
    AND (CASE WHEN q.channel = 'whatsapp' THEN l.phone_norm ELSE lower(trim(l.email)) END) != '';

ALTER TABLE leads ADD COLUMN wa_verified INTEGER;
ALTER TABLE leads ADD COLUMN wa_verified_at TEXT;

CREATE TABLE schedules (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL DEFAULT 'weekly' CHECK (kind IN ('weekly','once','cron')),
  time_hhmm TEXT NOT NULL DEFAULT '10:00',
  weekdays TEXT NOT NULL DEFAULT '0,1,2,3,4',
  run_at TEXT NOT NULL DEFAULT '',
  cron_expr TEXT NOT NULL DEFAULT '',
  channel TEXT NOT NULL CHECK (channel IN ('whatsapp','email')),
  accounts TEXT NOT NULL DEFAULT '[]',
  rotate INTEGER NOT NULL DEFAULT 0,
  project_id INTEGER,
  campaign_id INTEGER,
  template_id INTEGER,
  source_mode TEXT NOT NULL DEFAULT 'queue',
  source_filters TEXT NOT NULL DEFAULT '{}',
  count INTEGER NOT NULL DEFAULT 10,
  max_per_run INTEGER NOT NULL DEFAULT 0,
  delay_min INTEGER NOT NULL DEFAULT 45,
  delay_max INTEGER NOT NULL DEFAULT 120,
  quiet_start INTEGER NOT NULL DEFAULT 21,
  quiet_end INTEGER NOT NULL DEFAULT 9,
  respect_quiet INTEGER NOT NULL DEFAULT 1,
  missed_policy TEXT NOT NULL DEFAULT 'run_late' CHECK (missed_policy IN ('run_late','skip')),
  grace_minutes INTEGER NOT NULL DEFAULT 60,
  last_slot TEXT NOT NULL DEFAULT '',
  last_run_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE schedule_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  schedule_id INTEGER NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
  planned_at TEXT NOT NULL DEFAULT '',
  started_at TEXT,
  finished_at TEXT,
  trigger TEXT NOT NULL DEFAULT 'schedule',
  status TEXT NOT NULL DEFAULT 'running',
  sent INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  skipped INTEGER NOT NULL DEFAULT 0,
  reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX ix_sched_runs ON schedule_runs(schedule_id, id);
"""

# v5: plan-usage counters (services/usage_meter.py). One row per (scope, period, metric); `mac` is an HMAC under a
# per-install key, so a hand-edited or damaged row is detected and counts as "limit reached", not zero.
_V5 = """
CREATE TABLE usage_counters (
  scope TEXT NOT NULL,
  day TEXT NOT NULL,
  metric TEXT NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  mac TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (scope, day, metric)
);
"""

MIGRATIONS: list[tuple[int, str]] = [(1, _V1), (2, _V2), (3, _V3), (4, _V4), (5, _V5)]


def current_version(db: Database) -> int:
    c = db.conn()
    c.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    row = c.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return row["v"] or 0


def migrate(db: Database) -> int:
    ver = current_version(db)
    c = db.conn()
    for version, sql in MIGRATIONS:
        if version <= ver:
            continue
        # executescript manages its own transaction boundaries, so the version bump is inside the script
        try:
            c.executescript(
                f"BEGIN;\n{sql}\n"
                f"INSERT INTO schema_version(version, applied_at) VALUES ({int(version)}, datetime('now'));\nCOMMIT;"
            )
        except Exception:
            if c.in_transaction:  # a failed script must not leave a half-applied migration open
                c.execute("ROLLBACK")
            raise
        ver = version
    return ver
