import type { Env } from "./types";
import { nowSec } from "./util";

/**
 * Fixed-window counters kept in D1 (one upsert per check) -- same pattern as license-worker's
 * src/ratelimit.ts, reimplemented against platform-api's own `rate_limits` table (migrations/0002).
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
