import { Hono } from "hono";
import { providerConfigured, renderPasswordResetEmail, renderVerifyEmail, trySend } from "../email";
import { getDummyHash, hashPassword, verifyPassword } from "../password";
import { hit } from "../ratelimit";
import {
  clearCookieHeader,
  createSession,
  destroyAllSessionsForUser,
  destroySession,
  getSessionUser,
  setCookieHeader,
} from "../session";
import type { Env } from "../types";
import { base64urlEncode, json, log, newId, sha256Hex } from "../util";

const auth = new Hono<{ Bindings: Env }>();

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const MIN_PASSWORD_LEN = 8;
const VERIFY_TOKEN_TTL_MS = 24 * 3600 * 1000;
const RESET_TOKEN_TTL_MS = 3600 * 1000;

function normalizeEmail(email: string): string {
  return email.trim().toLowerCase();
}

/** SHA-256 of the connecting IP, truncated -- never the raw IP. */
async function ipHash(req: Request): Promise<string> {
  const ip = req.headers.get("cf-connecting-ip") || "";
  if (!ip) return "unknown";
  return (await sha256Hex(ip)).slice(0, 32);
}

function newToken(): string {
  return base64urlEncode(crypto.getRandomValues(new Uint8Array(32)));
}

async function readJsonBody(req: Request): Promise<Record<string, unknown> | null> {
  try {
    const body = await req.json();
    return body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  } catch {
    return null;
  }
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  role: string;
  onboardingCompleted: boolean;
  subscription: { status: string; planId: string | null };
  /** true only for trial/active -- the single signal the frontend gates the app on. */
  subscribed: boolean;
}

async function workspacesForUser(env: Env, userId: string): Promise<WorkspaceSummary[]> {
  const rows = await env.DB.prepare(
    `SELECT w.id AS id, w.name AS name, m.role AS role,
            p.onboarding_completed_at AS onboarding_completed_at,
            s.status AS sub_status, s.plan_id AS sub_plan_id
     FROM workspaces w
     JOIN workspace_members m ON m.workspace_id = w.id
     LEFT JOIN workspace_profiles p ON p.workspace_id = w.id
     LEFT JOIN workspace_subscriptions s ON s.workspace_id = w.id
     WHERE m.user_id = ?1
     ORDER BY w.created_at ASC`,
  )
    .bind(userId)
    .all<{
      id: string;
      name: string;
      role: string;
      onboarding_completed_at: string | null;
      sub_status: string | null;
      sub_plan_id: string | null;
    }>();
  return (rows.results ?? []).map((r) => {
    const status = r.sub_status ?? "none";
    return {
      id: r.id,
      name: r.name,
      role: r.role,
      onboardingCompleted: !!r.onboarding_completed_at,
      subscription: { status, planId: r.sub_plan_id },
      subscribed: status === "trial" || status === "active",
    };
  });
}

async function userRole(env: Env, userId: string): Promise<string> {
  const row = await env.DB.prepare(`SELECT role FROM users WHERE id = ?1`).bind(userId).first<{ role: string }>();
  return row?.role ?? "user";
}

function setSessionCookie(c: import("hono").Context<{ Bindings: Env }>, token: string, expiresAt: string) {
  const maxAge = Math.max(1, Math.floor((new Date(expiresAt).getTime() - Date.now()) / 1000));
  c.header("set-cookie", setCookieHeader(c.env, token, maxAge));
}

// POST /api/auth/signup
auth.post("/signup", async (c) => {
  const env = c.env;
  const ih = await ipHash(c.req.raw);
  const wait = await hit(env, "signup:" + ih, 3600, 10);
  if (wait) {
    return json({ error: "Too many attempts. Please try again later." }, 429, { "retry-after": String(wait) });
  }

  const body = await readJsonBody(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  const emailRaw = typeof body.email === "string" ? body.email.trim() : "";
  const password = typeof body.password === "string" ? body.password : "";
  const name = typeof body.name === "string" ? body.name.trim().slice(0, 120) : "";

  if (!EMAIL_RE.test(emailRaw)) return json({ error: "Please provide a valid email address" }, 400);
  if (password.length < MIN_PASSWORD_LEN) {
    return json({ error: `Password must be at least ${MIN_PASSWORD_LEN} characters` }, 400);
  }

  const emailNorm = normalizeEmail(emailRaw);
  const existing = await env.DB.prepare(`SELECT id FROM users WHERE email_norm = ?1`).bind(emailNorm).first();
  if (existing) {
    // Generic, non-revealing error -- do NOT say "email already registered" (user-enumeration leak).
    return json({ error: "Could not create account with these details" }, 400);
  }

  const passwordHash = await hashPassword(password);
  const userId = newId("usr");
  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO users (id, email, email_norm, password_hash, email_verified, name, created_at, updated_at)
     VALUES (?1, ?2, ?3, ?4, 0, ?5, ?6, ?6)`,
  )
    .bind(userId, emailRaw, emailNorm, passwordHash, name, now)
    .run();

  const wsName = `${name || emailNorm.split("@")[0]}'s workspace`;
  const wsId = newId("ws");
  await env.DB.prepare(
    `INSERT INTO workspaces (id, name, owner_user_id, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?4)`,
  )
    .bind(wsId, wsName, userId, now)
    .run();
  await env.DB.prepare(
    `INSERT INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?1, ?2, 'owner', ?3)`,
  )
    .bind(wsId, userId, now)
    .run();

  const { token, expiresAt } = await createSession(env, userId, c.req.raw);
  setSessionCookie(c, token, expiresAt);

  return json(
    {
      user: { id: userId, email: emailRaw, name, emailVerified: false, role: "user" },
      workspace: { id: wsId, name: wsName },
    },
    201,
  );
});

// POST /api/auth/login
auth.post("/login", async (c) => {
  const env = c.env;
  const ih = await ipHash(c.req.raw);

  const body = await readJsonBody(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const emailRaw = typeof body.email === "string" ? body.email.trim() : "";
  const password = typeof body.password === "string" ? body.password : "";
  const emailNorm = normalizeEmail(emailRaw);

  const ipWait = await hit(env, "login:ip:" + ih, 3600, 10);
  const emailWait = emailNorm ? await hit(env, "login:email:" + emailNorm, 3600, 10) : 0;
  if (ipWait || emailWait) {
    return json(
      { error: "Too many attempts. Please try again later." },
      429,
      { "retry-after": String(Math.max(ipWait, emailWait)) },
    );
  }

  const userRow = await env.DB.prepare(
    `SELECT id, email, name, password_hash, email_verified FROM users WHERE email_norm = ?1`,
  )
    .bind(emailNorm)
    .first<{ id: string; email: string; name: string; password_hash: string; email_verified: number }>();

  // Always run verifyPassword against something -- a dummy hash when there's no such user -- so a wrong
  // password and a nonexistent account take the same amount of time and the same code path.
  const dummy = await getDummyHash();
  const ok = await verifyPassword(password, userRow?.password_hash ?? dummy);
  const success = !!userRow && ok;

  const now = new Date().toISOString();
  await env.DB.prepare(`INSERT INTO login_attempts (email_norm, ip_hash, ts, ok) VALUES (?1, ?2, ?3, ?4)`)
    .bind(emailNorm, ih, now, success ? 1 : 0)
    .run();

  if (!success || !userRow) {
    return json({ error: "Invalid email or password" }, 401);
  }

  const { token, expiresAt } = await createSession(env, userRow.id, c.req.raw);
  setSessionCookie(c, token, expiresAt);
  const workspaces = await workspacesForUser(env, userRow.id);

  return json({
    user: {
      id: userRow.id,
      email: userRow.email,
      name: userRow.name,
      emailVerified: !!userRow.email_verified,
      role: await userRole(env, userRow.id),
    },
    workspaces,
  });
});

// POST /api/auth/logout -- idempotent, 204 whether or not there was a live session.
auth.post("/logout", async (c) => {
  await destroySession(c.env, c.req.raw);
  c.header("set-cookie", clearCookieHeader(c.env));
  return c.body(null, 204);
});

// GET /api/auth/me
auth.get("/me", async (c) => {
  const result = await getSessionUser(c.env, c.req.raw);
  if (!result) return json({ error: "Not authenticated" }, 401);
  const workspaces = await workspacesForUser(c.env, result.user.id);
  return json({ user: { ...result.user, role: await userRole(c.env, result.user.id) }, workspaces });
});

// POST /api/auth/verify-email/request -- requires a session.
auth.post("/verify-email/request", async (c) => {
  const env = c.env;
  const result = await getSessionUser(env, c.req.raw);
  if (!result) return json({ error: "Not authenticated" }, 401);

  const token = newToken();
  const tokenHash = await sha256Hex(token); // id = SHA-256(token), same pattern as sessions
  const now = new Date();
  const expires = new Date(now.getTime() + VERIFY_TOKEN_TTL_MS);
  await env.DB.prepare(
    `INSERT INTO email_verification_tokens (id, user_id, created_at, expires_at, used_at)
     VALUES (?1, ?2, ?3, ?4, NULL)`,
  )
    .bind(tokenHash, result.user.id, now.toISOString(), expires.toISOString())
    .run();

  if (!providerConfigured(env)) {
    log("info", "verify-email requested but email provider not configured", { user: result.user.id });
    return json({ sent: false, reason: "email_not_configured" });
  }

  const link = `${env.WEB_ORIGIN}/verify-email?token=${token}`;
  const outcome = await trySend(env, result.user.email, renderVerifyEmail(link));
  return json({ sent: outcome.sent, reason: outcome.reason });
});

// POST /api/auth/verify-email/confirm
auth.post("/verify-email/confirm", async (c) => {
  const env = c.env;
  const body = await readJsonBody(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const token = typeof body.token === "string" ? body.token : "";
  if (!token) return json({ error: "Invalid or expired token" }, 400);

  const tokenHash = await sha256Hex(token);
  const row = await env.DB.prepare(
    `SELECT id, user_id, expires_at, used_at FROM email_verification_tokens WHERE id = ?1`,
  )
    .bind(tokenHash)
    .first<{ id: string; user_id: string; expires_at: string; used_at: string | null }>();
  if (!row || row.used_at || new Date(row.expires_at).getTime() <= Date.now()) {
    return json({ error: "Invalid or expired token" }, 400);
  }

  const now = new Date().toISOString();
  await env.DB.prepare(`UPDATE email_verification_tokens SET used_at = ?2 WHERE id = ?1`).bind(tokenHash, now).run();
  await env.DB.prepare(`UPDATE users SET email_verified = 1, updated_at = ?2 WHERE id = ?1`)
    .bind(row.user_id, now)
    .run();

  return json({ ok: true });
});

// POST /api/auth/forgot-password -- always returns the same generic success shape.
auth.post("/forgot-password", async (c) => {
  const env = c.env;
  const ih = await ipHash(c.req.raw);
  const body = (await readJsonBody(c.req.raw)) ?? {};
  const emailRaw = typeof body.email === "string" ? body.email.trim() : "";
  const emailNorm = normalizeEmail(emailRaw);

  const ipWait = await hit(env, "forgot:ip:" + ih, 3600, 10);
  const emailWait = emailNorm ? await hit(env, "forgot:email:" + emailNorm, 3600, 10) : 0;
  if (ipWait || emailWait) {
    return json(
      { error: "Too many attempts. Please try again later." },
      429,
      { "retry-after": String(Math.max(ipWait, emailWait)) },
    );
  }

  const GENERIC = { ok: true, message: "If an account exists, we've sent a reset link" };

  if (EMAIL_RE.test(emailRaw)) {
    const userRow = await env.DB.prepare(`SELECT id, email FROM users WHERE email_norm = ?1`)
      .bind(emailNorm)
      .first<{ id: string; email: string }>();
    if (userRow) {
      const token = newToken();
      const tokenHash = await sha256Hex(token);
      const now = new Date();
      const expires = new Date(now.getTime() + RESET_TOKEN_TTL_MS);
      await env.DB.prepare(
        `INSERT INTO password_reset_tokens (id, user_id, created_at, expires_at, used_at)
         VALUES (?1, ?2, ?3, ?4, NULL)`,
      )
        .bind(tokenHash, userRow.id, now.toISOString(), expires.toISOString())
        .run();

      if (providerConfigured(env)) {
        const link = `${env.WEB_ORIGIN}/reset-password?token=${token}`;
        await trySend(env, userRow.email, renderPasswordResetEmail(link));
      } else {
        log("info", "password reset requested but email provider not configured", { user: userRow.id });
      }
    }
  }

  // Same response whether or not the account exists -- classic enumeration defense.
  return json(GENERIC);
});

// POST /api/auth/reset-password
auth.post("/reset-password", async (c) => {
  const env = c.env;
  const body = await readJsonBody(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const token = typeof body.token === "string" ? body.token : "";
  const newPassword = typeof body.newPassword === "string" ? body.newPassword : "";
  if (!token) return json({ error: "Invalid or expired token" }, 400);
  if (newPassword.length < MIN_PASSWORD_LEN) {
    return json({ error: `Password must be at least ${MIN_PASSWORD_LEN} characters` }, 400);
  }

  const tokenHash = await sha256Hex(token);
  const row = await env.DB.prepare(
    `SELECT id, user_id, expires_at, used_at FROM password_reset_tokens WHERE id = ?1`,
  )
    .bind(tokenHash)
    .first<{ id: string; user_id: string; expires_at: string; used_at: string | null }>();
  if (!row || row.used_at || new Date(row.expires_at).getTime() <= Date.now()) {
    return json({ error: "Invalid or expired token" }, 400);
  }

  const passwordHash = await hashPassword(newPassword);
  const now = new Date().toISOString();
  await env.DB.prepare(`UPDATE users SET password_hash = ?2, updated_at = ?3 WHERE id = ?1`)
    .bind(row.user_id, passwordHash, now)
    .run();
  await env.DB.prepare(`UPDATE password_reset_tokens SET used_at = ?2 WHERE id = ?1`).bind(tokenHash, now).run();

  // A password reset invalidates every other logged-in session, including whatever session (if any)
  // initiated the reset -- the caller must log in again with the new password.
  await destroyAllSessionsForUser(env, row.user_id);

  return json({ ok: true });
});

// PUT /api/auth/account { name }
auth.put("/account", async (c) => {
  const result = await getSessionUser(c.env, c.req.raw);
  if (!result) return json({ error: "Not authenticated" }, 401);
  const body = await readJsonBody(c.req.raw);
  const name = typeof body?.name === "string" ? body.name.trim().slice(0, 120) : null;
  if (name === null) return json({ error: "name is required" }, 400);
  await c.env.DB.prepare(`UPDATE users SET name = ?2, updated_at = ?3 WHERE id = ?1`).bind(result.user.id, name, new Date().toISOString()).run();
  return json({ user: { ...result.user, name, role: await userRole(c.env, result.user.id) } });
});

// POST /api/auth/change-password { currentPassword, newPassword } -- other sessions are signed out; this one continues.
auth.post("/change-password", async (c) => {
  const env = c.env;
  const result = await getSessionUser(env, c.req.raw);
  if (!result) return json({ error: "Not authenticated" }, 401);
  const ih = await ipHash(c.req.raw);
  const wait = await hit(env, "chpw:" + result.user.id, 3600, 10);
  if (wait) return json({ error: "Too many attempts. Please try again later." }, 429, { "retry-after": String(wait) });
  const body = await readJsonBody(c.req.raw);
  const current = typeof body?.currentPassword === "string" ? body.currentPassword : "";
  const next = typeof body?.newPassword === "string" ? body.newPassword : "";
  if (next.length < MIN_PASSWORD_LEN) return json({ error: `Password must be at least ${MIN_PASSWORD_LEN} characters` }, 400);
  const row = await env.DB.prepare(`SELECT password_hash FROM users WHERE id = ?1`).bind(result.user.id).first<{ password_hash: string }>();
  if (!row || !(await verifyPassword(current, row.password_hash))) return json({ error: "Current password is incorrect" }, 400);
  await env.DB.prepare(`UPDATE users SET password_hash = ?2, updated_at = ?3 WHERE id = ?1`)
    .bind(result.user.id, await hashPassword(next), new Date().toISOString())
    .run();
  await destroyAllSessionsForUser(env, result.user.id);
  const { token, expiresAt } = await createSession(env, result.user.id, c.req.raw);
  setSessionCookie(c, token, expiresAt);
  void ih;
  return json({ ok: true });
});

export default auth;
