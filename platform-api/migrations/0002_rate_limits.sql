-- Rate limiting for the auth endpoints (signup/login/forgot-password), same fixed-window-counter table
-- shape as license-worker's rate_limits table -- one row per bucket, updated with a single UPSERT per check.
CREATE TABLE rate_limits (
  bucket TEXT PRIMARY KEY,
  window INTEGER NOT NULL,
  count INTEGER NOT NULL,
  expires_at INTEGER NOT NULL DEFAULT 0
) WITHOUT ROWID;
