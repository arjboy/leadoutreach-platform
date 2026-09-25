export interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
  LIVE_HUB: DurableObjectNamespace<import("./live").LiveHub>;
  // secrets
  SIGNING_PRIVATE_KEY: string; // base64 of the 32-byte Ed25519 seed
  KEY_HMAC_SECRET: string; // base64 of 32 bytes
  ENGINE_KEY: string; // base64 of 32 bytes
  ADMIN_TOKEN: string; // ignored once a dashboard-rotated credential exists in admin_credentials
  RESEND_API_KEY?: string;
  // store integrations: each endpoint answers 404 until its secret exists
  WEBHOOK_SECRET?: string;
  SHOPIFY_WEBHOOK_SECRET?: string;
  WOOCOMMERCE_WEBHOOK_SECRET?: string;
  STRIPE_WEBHOOK_SECRET?: string;
  RAZORPAY_WEBHOOK_SECRET?: string;
  AUTO_REVOKE_ON_REFUND?: string;
  // vars
  PUBLISHER_NAME?: string;
  PRODUCT_NAME?: string;
  SUPPORT_EMAIL?: string;
  DOWNLOAD_URL?: string;
  FROM_EMAIL?: string;
  OFFLINE_GRACE_DAYS?: string;
  RATE_IP_PER_MIN?: string;
  RATE_KEY_PER_MIN?: string;
  FAIL_LOCK_PER_HOUR?: string;
  ADMIN_RATE_PER_MIN?: string;
  LIVE_SHARDS?: string;
  LIVE_MAX_SOCKETS_PER_HUB?: string;
  LIVE_CONNECT_PER_MIN?: string;
}

export type Plan = "week" | "year" | "lifetime" | "custom";
export type Status = "unused" | "active" | "revoked" | "expired";

export interface LicenseRow {
  id: string;
  key_hash: string;
  key_hint: string;
  plan: Plan;
  status: Status;
  redeem_by: number | null;
  created_at: number;
  activated_at: number | null;
  expires_at: number | null;
  machine_hash: string | null;
  machine_parts_json: string | null;
  activation_count: number;
  last_seen_at: number | null;
  last_country: string | null;
  app_version: string | null;
  os: string | null;
  stats_opt_in: number;
  usage_json: string | null;
  customer_name: string | null;
  customer_email: string | null;
  notes: string | null;
  batch_id: string | null;
  emailed_at: number | null;
  emailed_to: string | null;
  transfers_remaining: number;
  transfers_used: number;
  term_seconds: number | null; // plan "custom" only
  entitlements_json: string | null;
  plan_id: string | null;
}

export interface Machine {
  id_hash: string;
  parts: Record<string, string>;
}
