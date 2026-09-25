-- Entitlements, plan templates, SKU mapping, store orders, enforced updates.
ALTER TABLE licenses ADD COLUMN entitlements_json TEXT;
ALTER TABLE licenses ADD COLUMN plan_id TEXT;
ALTER TABLE releases ADD COLUMN enforce_after INTEGER;

CREATE TABLE plans (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  description TEXT,
  term_seconds INTEGER,                  -- NULL = lifetime
  entitlements_json TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);

CREATE TABLE skus (
  sku TEXT PRIMARY KEY COLLATE NOCASE,
  plan_id TEXT NOT NULL,
  quantity_per_unit INTEGER NOT NULL DEFAULT 1,
  note TEXT
);

CREATE TABLE orders (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  order_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('paid','refunded','cancelled','failed','unmapped')),
  customer_name TEXT,
  customer_email TEXT,
  sku TEXT,
  quantity INTEGER,
  license_ids_json TEXT,
  emailed_at INTEGER,
  email_error TEXT,
  amount TEXT,
  currency TEXT,
  raw_sha256 TEXT,
  created_at INTEGER NOT NULL,
  is_test INTEGER NOT NULL DEFAULT 0,
  external_ref TEXT,                     -- e.g. Stripe payment_intent, Razorpay payment id (used to match refunds)
  items_json TEXT,
  pending_json TEXT,                     -- encrypted e-mail(s) holding the keys until sent / marked sent
  note TEXT,
  UNIQUE (provider, order_id)
);
CREATE INDEX idx_orders_created ON orders(created_at DESC);
CREATE INDEX idx_orders_ref ON orders(external_ref);

-- default plan templates (editable in the dashboard)
INSERT INTO plans (id, name, description, term_seconds, entitlements_json, active, created_at) VALUES
('plan_trial', 'Trial', '3-day trial with small limits', 259200,
 '{"v":1,"limits":{"leads_per_day":25,"leads_per_month":75,"searches_per_day":5,"messages_per_day":25,"whatsapp_accounts":1,"email_accounts":1,"projects":1},"features":{"schedules":false,"rotation":false,"enrichment":true,"import":true,"export":false,"google_signin":true,"live_announcements":true,"campaigns":false},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}',
 1, strftime('%s','now')),
('plan_starter', 'Starter', '1 month, entry limits', 2592000,
 '{"v":1,"limits":{"leads_per_day":100,"leads_per_month":2000,"searches_per_day":20,"messages_per_day":100,"whatsapp_accounts":1,"email_accounts":1,"projects":3},"features":{"schedules":true,"rotation":false,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}',
 1, strftime('%s','now')),
('plan_pro', 'Pro', '1 year, generous limits', 31536000,
 '{"v":1,"limits":{"leads_per_day":500,"leads_per_month":10000,"searches_per_day":100,"messages_per_day":500,"whatsapp_accounts":3,"email_accounts":3,"projects":20},"features":{"schedules":true,"rotation":true,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}',
 1, strftime('%s','now')),
('plan_unlimited', 'Unlimited', 'Lifetime, no limits', NULL,
 '{"v":1,"limits":{"leads_per_day":null,"leads_per_month":null,"searches_per_day":null,"messages_per_day":null,"whatsapp_accounts":null,"email_accounts":null,"projects":null},"features":{"schedules":true,"rotation":true,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}',
 1, strftime('%s','now'));

-- existing keys keep today's behaviour: everything unlimited / enabled
UPDATE licenses SET entitlements_json =
 '{"v":1,"limits":{"leads_per_day":null,"leads_per_month":null,"searches_per_day":null,"messages_per_day":null,"whatsapp_accounts":null,"email_accounts":null,"projects":null},"features":{"schedules":true,"rotation":true,"enrichment":true,"import":true,"export":true,"google_signin":true,"live_announcements":true,"campaigns":true},"policy":{"min_app_version":null,"offline_grace_days":null,"expiry_grace_days":0}}'
 WHERE entitlements_json IS NULL;
