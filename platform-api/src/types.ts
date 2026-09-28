export interface Env {
  DB: D1Database;
  // vars (see wrangler.jsonc)
  COOKIE_DOMAIN?: string; // non-empty adds `Domain=...` to the session cookie; empty => host-only cookie
  WEB_ORIGIN: string; // the platform-web frontend origin; used for CORS and email links
  SUPPORT_EMAIL?: string;
  // Neither is configured in production yet, on purpose -- providerConfigured(env) in email.ts gates on both.
  RESEND_API_KEY?: string;
  FROM_EMAIL?: string;
}
