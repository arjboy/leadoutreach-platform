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

MIGRATIONS: list[tuple[int, str]] = [(1, _V1), (2, _V2), (3, _V3)]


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
