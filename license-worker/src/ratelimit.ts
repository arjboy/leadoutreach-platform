import type { Env } from "./types";
import { nowSec } from "./util";

/**
 * Fixed-window counters kept in D1 (one upsert per check).
 * Returns 0 when allowed, otherwise the seconds until the window resets.
 */
export async function hit(env: Env, bucket: string, windowSec: number, limit: number): Promise<number> {
  const now = nowSec();
  const win = Math.floor(now / windowSec);
  const row = await env.DB.prepare(
    `INSERT INTO rate_limits (bucket, window, count, expires_at) VALUES (?1, ?2, 1, ?3)
     ON CONFLICT(bucket) DO UPDATE SET
       count = CASE WHEN window = ?2 THEN count + 1 ELSE 1 END,
       window = ?2,
       expires_at = ?3
     RETURNING count`,
  )
    .bind(bucket, win, (win + 1) * windowSec)
    .first<{ count: number }>();
  const count = row?.count ?? 1;
  if (count > limit) return Math.max(1, (win + 1) * windowSec - now);
  return 0;
}

/** Read-only view of a counter (for the persistent failure lock). */
export async function peek(env: Env, bucket: string, windowSec: number): Promise<number> {
  const win = Math.floor(nowSec() / windowSec);
  const row = await env.DB.prepare("SELECT count FROM rate_limits WHERE bucket = ?1 AND window = ?2")
    .bind(bucket, win)
    .first<{ count: number }>();
  return row?.count ?? 0;
}

/** Cheap opportunistic housekeeping, called on ~1% of requests via waitUntil. */
export async function cleanup(env: Env): Promise<void> {
  const now = nowSec();
  await env.DB.batch([
    env.DB.prepare("DELETE FROM rate_limits WHERE expires_at < ?1").bind(now),
    env.DB.prepare("UPDATE orders SET pending_json = NULL WHERE pending_json IS NOT NULL AND created_at < ?1").bind(now - 30 * 86400),
    env.DB.prepare("DELETE FROM usage_reports WHERE ts < ?1").bind(now - 90 * 86400),
    env.DB.prepare("DELETE FROM usage_daily WHERE day < date(?1, 'unixepoch')").bind(now - 400 * 86400),
    env.DB.prepare("DELETE FROM activation_log WHERE ts < ?1").bind(now - 400 * 86400),
    // failed-login noise only; real admin actions are never pruned
    env.DB.prepare("DELETE FROM admin_audit WHERE actor = 'anonymous' AND ts < ?1").bind(now - 60 * 86400),
  ]);
}
