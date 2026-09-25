-- Dashboard-rotated admin token. When a row exists, ONLY it is accepted (the ADMIN_TOKEN secret is ignored).
-- Only a salted (HMAC-SHA256 with KEY_HMAC_SECRET) hash is stored, never the token.
CREATE TABLE admin_credentials (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  created_by_ip_country TEXT
);
