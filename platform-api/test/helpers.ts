import { env, exports } from "cloudflare:workers";

// Typed as `any` for the env vars (bindings differ per test), but DB keeps its real D1Database type so
// `.first<T>()`/`.all<T>()` generics work in test files.
export const E = env as unknown as { DB: D1Database } & Record<string, any>;

export interface CallResult {
  status: number;
  body: any;
  text: string;
  headers: Headers;
}

function extractCookie(headers: Headers): string | null {
  const raw = headers.get("set-cookie");
  if (!raw) return null;
  const m = raw.match(/^lo_session=([^;]*)/);
  return m ? m[0] : null;
}

export async function call(
  path: string,
  init: RequestInit & { ip?: string; cookie?: string; origin?: string } = {},
): Promise<CallResult> {
  const headers = new Headers(init.headers as any);
  if (!headers.has("content-type") && init.body) headers.set("content-type", "application/json");
  headers.set("cf-connecting-ip", init.ip ?? "203.0.113.5");
  if (init.cookie) headers.set("cookie", init.cookie);
  if (init.origin) headers.set("origin", init.origin);
  const res = await (exports as any).default.fetch(
    new Request("https://platform-api.test" + path, { ...init, headers }),
  );
  const text = await res.text();
  let body: any = null;
  try {
    body = JSON.parse(text);
  } catch {}
  return { status: res.status, body, text, headers: res.headers };
}

export const post = (path: string, data: unknown, extra: any = {}) =>
  call(path, { method: "POST", body: JSON.stringify(data), ...extra });

export const get = (path: string, extra: any = {}) => call(path, { method: "GET", ...extra });

/** Signs up a fresh user and returns its session cookie plus the response body. */
export async function signupAndGetCookie(email: string, password = "correct horse battery staple", name = "") {
  const r = await post("/api/auth/signup", { email, password, name });
  if (r.status !== 201) throw new Error("signup failed: " + r.text);
  const cookie = extractCookie(r.headers);
  if (!cookie) throw new Error("no session cookie on signup response");
  return { cookie, body: r.body };
}

export { extractCookie };

export async function resetDb() {
  const tables = [
    "workflow_runs", "workflows", "campaigns", "outreach_messages", "sequence_enrollments", "sequence_steps", "sequences",
    "ad_drafts", "social_posts", "media_assets", "content_items", "ai_messages", "ai_keys", "workspace_settings",
    "workspace_profiles",
    // Phase 12 CRM tables first -- carry FKs into workspaces/users.
    "lead_tasks",
    "lead_activity",
    "leads",
    // Phase 6 entitlements tables first -- several carry FKs into workspaces/plans/features/usage_metrics.
    "billing_events", "usage_events",
    "admin_audit",
    "workspace_feature_overrides",
    "workspace_limit_overrides",
    "workspace_subscriptions",
    "plan_features",
    "plan_limits",
    "plans",
    "features",
    "usage_metrics",
    // Phase 1/2 tables.
    "login_attempts",
    "workspace_members",
    "workspaces",
    "password_reset_tokens",
    "email_verification_tokens",
    "sessions",
    "users",
    "rate_limits",
  ];
  await E.DB.batch(tables.map((t) => E.DB.prepare(`DELETE FROM ${t}`)));
}

/** Promotes an already-signed-up user straight to admin/super_admin, bypassing the bootstrap-token flow --
 * for tests that need an admin session without exercising bootstrap itself. */
export async function makeAdmin(userId: string, role: "admin" | "super_admin" = "admin") {
  await E.DB.prepare(`UPDATE users SET role = ?2 WHERE id = ?1`).bind(userId, role).run();
}
