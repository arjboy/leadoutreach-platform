import type { Env } from "./types";
import { base64urlEncode, sha256Hex } from "./util";

const COOKIE_NAME = "lo_session";
const SESSION_TTL_SEC = 30 * 24 * 3600; // 30 days
const BUMP_THRESHOLD_MS = 5 * 60 * 1000; // don't write last_seen_at on every single request

export interface SessionUser {
  id: string;
  email: string;
  name: string;
  emailVerified: boolean;
}

export interface SessionRow {
  id: string;
  user_id: string;
  expires_at: string;
  last_seen_at: string;
}

function parseCookies(req: Request): Record<string, string> {
  const header = req.headers.get("cookie") || "";
  const out: Record<string, string> = {};
  for (const part of header.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (!k) continue;
    try {
      out[k] = decodeURIComponent(v);
    } catch {
      out[k] = v;
    }
  }
  return out;
}

function cookieAttrs(env: Env, maxAgeSec: number): string {
  const attrs = ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", `Max-Age=${maxAgeSec}`];
  if (env.COOKIE_DOMAIN) attrs.push(`Domain=${env.COOKIE_DOMAIN}`);
  return attrs.join("; ");
}

export function setCookieHeader(env: Env, token: string, maxAgeSec: number): string {
  return `${COOKIE_NAME}=${token}; ${cookieAttrs(env, maxAgeSec)}`;
}

export function clearCookieHeader(env: Env): string {
  return `${COOKIE_NAME}=; ${cookieAttrs(env, 0)}`;
}

/** SHA-256 of the connecting IP, truncated -- never the raw IP (mirrors license-worker's IP-hashing
 * discipline, just unkeyed since platform-api has no shared HMAC secret). */
async function ipHash(req: Request): Promise<string> {
  const ip = req.headers.get("cf-connecting-ip") || "";
  if (!ip) return "";
  return (await sha256Hex(ip)).slice(0, 32);
}

export async function createSession(
  env: Env,
  userId: string,
  req: Request,
): Promise<{ token: string; expiresAt: string }> {
  const tokenBytes = crypto.getRandomValues(new Uint8Array(32));
  const token = base64urlEncode(tokenBytes);
  const id = await sha256Hex(token); // stored id is the hash; raw token never touches the DB
  const now = new Date();
  const expires = new Date(now.getTime() + SESSION_TTL_SEC * 1000);
  const userAgent = (req.headers.get("user-agent") || "").slice(0, 200);
  const ip = await ipHash(req);

  await env.DB.prepare(
    `INSERT INTO sessions (id, user_id, created_at, expires_at, last_seen_at, user_agent, ip_hash)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)`,
  )
    .bind(id, userId, now.toISOString(), expires.toISOString(), now.toISOString(), userAgent, ip)
    .run();

  return { token, expiresAt: expires.toISOString() };
}

export async function getSessionUser(env: Env, req: Request): Promise<{ user: SessionUser; session: SessionRow } | null> {
  const cookies = parseCookies(req);
  const token = cookies[COOKIE_NAME];
  if (!token) return null;

  const id = await sha256Hex(token);
  const session = await env.DB.prepare(`SELECT id, user_id, expires_at, last_seen_at FROM sessions WHERE id = ?1`)
    .bind(id)
    .first<SessionRow>();
  if (!session) return null;
  if (new Date(session.expires_at).getTime() <= Date.now()) return null;

  const userRow = await env.DB.prepare(`SELECT id, email, name, email_verified FROM users WHERE id = ?1`)
    .bind(session.user_id)
    .first<{ id: string; email: string; name: string; email_verified: number }>();
  if (!userRow) return null;

  const now = Date.now();
  if (now - new Date(session.last_seen_at).getTime() > BUMP_THRESHOLD_MS) {
    const nowIso = new Date(now).toISOString();
    await env.DB.prepare(`UPDATE sessions SET last_seen_at = ?2 WHERE id = ?1`).bind(id, nowIso).run();
    session.last_seen_at = nowIso;
  }

  return {
    user: { id: userRow.id, email: userRow.email, name: userRow.name, emailVerified: !!userRow.email_verified },
    session,
  };
}

/** Idempotent: deletes the session for the current cookie if there is one. */
export async function destroySession(env: Env, req: Request): Promise<void> {
  const cookies = parseCookies(req);
  const token = cookies[COOKIE_NAME];
  if (!token) return;
  const id = await sha256Hex(token);
  await env.DB.prepare(`DELETE FROM sessions WHERE id = ?1`).bind(id).run();
}

/** Invalidates every session for a user -- used by password reset so a reset logs out every other device. */
export async function destroyAllSessionsForUser(env: Env, userId: string): Promise<void> {
  await env.DB.prepare(`DELETE FROM sessions WHERE user_id = ?1`).bind(userId).run();
}
