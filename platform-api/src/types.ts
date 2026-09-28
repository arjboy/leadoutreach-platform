export interface Env {
  DB: D1Database;
  // vars (see wrangler.jsonc)
  COOKIE_DOMAIN?: string; // non-empty adds `Domain=...` to the session cookie; empty => host-only cookie
  WEB_ORIGIN: string; // the platform-web frontend origin; used for CORS and email links
  SUPPORT_EMAIL?: string;
  // Neither is configured in production yet, on purpose -- providerConfigured(env) in email.ts gates on both.
  RESEND_API_KEY?: string;
  FROM_EMAIL?: string;
  // One-time bootstrap secret for promoting the very first admin (see src/rbac.ts). Empty string in
  // committed config on purpose -- set the real value only via `wrangler secret put` / .dev.vars, never here.
  BOOTSTRAP_ADMIN_TOKEN?: string;
}
