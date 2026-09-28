-- Phase 1: accounts, sessions, workspaces. Separate database from license-worker's `leadgen-license` DB by
-- design (see 2026-09-28 architecture decision) -- this platform never touches license/device rows directly;
-- desktop entitlement stays owned by license-worker.

CREATE TABLE users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  email_norm TEXT NOT NULL,                    -- lower(trim(email)); the actual uniqueness/lookup key
  password_hash TEXT NOT NULL,                 -- PBKDF2-SHA256, encoded "iterations$salt_b64$hash_b64"
  email_verified INTEGER NOT NULL DEFAULT 0,
  name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX ux_users_email_norm ON users(email_norm);

-- Session id stored here is SHA-256 of the actual random session token; the raw token exists only in the
-- httpOnly cookie. A DB read alone can never impersonate a session.
CREATE TABLE sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  user_agent TEXT NOT NULL DEFAULT '',
  ip_hash TEXT NOT NULL DEFAULT ''             -- salted hash, never the raw IP (mirrors license-worker's stats.ts)
);
CREATE INDEX ix_sessions_user ON sessions(user_id);
CREATE INDEX ix_sessions_expires ON sessions(expires_at);

-- Same hashed-token-at-rest pattern as sessions: id is SHA-256 of the token that goes in the email link.
CREATE TABLE email_verification_tokens (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX ix_evt_user ON email_verification_tokens(user_id);

CREATE TABLE password_reset_tokens (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  used_at TEXT
);
CREATE INDEX ix_prt_user ON password_reset_tokens(user_id);

CREATE TABLE workspaces (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  owner_user_id TEXT NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX ix_workspaces_owner ON workspaces(owner_user_id);

CREATE TABLE workspace_members (
  workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'owner' CHECK (role IN ('owner', 'admin', 'member')),
  created_at TEXT NOT NULL,
  PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX ix_ws_members_user ON workspace_members(user_id);

CREATE TABLE login_attempts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email_norm TEXT NOT NULL,
  ip_hash TEXT NOT NULL DEFAULT '',
  ts TEXT NOT NULL,
  ok INTEGER NOT NULL
);
CREATE INDEX ix_login_attempts_email ON login_attempts(email_norm, ts);
CREATE INDEX ix_login_attempts_ip ON login_attempts(ip_hash, ts);
