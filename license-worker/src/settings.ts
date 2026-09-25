import type { Env } from "./types";

export const INTERVAL_MIN = 300;
export const INTERVAL_MAX = 86400;
export const INTERVAL_DEFAULT = 3600;

export const clampInterval = (n: unknown): number => {
  const v = typeof n === "number" ? n : parseInt(String(n ?? ""), 10);
  if (!Number.isFinite(v)) return INTERVAL_DEFAULT;
  return Math.min(INTERVAL_MAX, Math.max(INTERVAL_MIN, Math.round(v)));
};

/** Seconds between the app's license/announcement checks (D1 setting; default 3600, clamped 300..86400). */
export async function getCheckInterval(env: Env): Promise<number> {
  try {
    const r = await env.DB.prepare("SELECT value FROM settings WHERE key = 'check_interval_seconds'").first<{ value: string }>();
    return r ? clampInterval(r.value) : INTERVAL_DEFAULT;
  } catch {
    return INTERVAL_DEFAULT;
  }
}

export async function setCheckInterval(env: Env, seconds: number, now: number): Promise<number> {
  const v = clampInterval(seconds);
  await env.DB.prepare(
    "INSERT INTO settings (key, value, updated_at) VALUES ('check_interval_seconds', ?1, ?2) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
  )
    .bind(String(v), now)
    .run();
  return v;
}
