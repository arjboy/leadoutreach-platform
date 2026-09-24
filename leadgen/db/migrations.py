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

MIGRATIONS: list[tuple[int, str]] = [(1, _V1)]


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
        c.executescript(
            f"BEGIN;\n{sql}\n"
            f"INSERT INTO schema_version(version, applied_at) VALUES ({int(version)}, datetime('now'));\nCOMMIT;"
        )
        ver = version
    return ver
