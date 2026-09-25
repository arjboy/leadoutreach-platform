import type { Env } from "./types";
import { dayString } from "./util";

const DAY = 86400;

/** Materialize lazy expiries so status filters and counts are accurate. */
export async function materializeExpiry(env: Env, now: number) {
  await env.DB.batch([
    env.DB.prepare("UPDATE licenses SET status = 'expired' WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?1").bind(now),
    env.DB.prepare(
      "UPDATE licenses SET status = 'expired' WHERE status = 'unused' AND activated_at IS NULL AND redeem_by IS NOT NULL AND redeem_by <= ?1",
    ).bind(now),
    env.DB.prepare(
      "UPDATE licenses SET status = 'expired' WHERE status = 'unused' AND activated_at IS NOT NULL AND expires_at IS NOT NULL AND expires_at <= ?1",
    ).bind(now),
  ]);
}

export async function overview(env: Env, now: number) {
  await materializeExpiry(env, now);
  const d24 = now - DAY;
  const d7 = now - 7 * DAY;
  const d30 = now - 30 * DAY;
  const day7 = dayString(now - 6 * DAY); // 7 calendar days incl. today
  const day30 = dayString(now - 29 * DAY);
  const [devs, byStatus, byPlan, expiring, versions, countries, usage, agg7, agg30, recent, total] = await env.DB.batch([
    env.DB.prepare(
      `SELECT COUNT(*) AS total,
         COALESCE(SUM(last_seen >= ?1),0) AS d24, COALESCE(SUM(last_seen >= ?2),0) AS d7, COALESCE(SUM(last_seen >= ?3),0) AS d30
       FROM devices WHERE released_at IS NULL AND license_id IN (SELECT id FROM licenses WHERE status NOT IN ('revoked','expired'))`,
    ).bind(d24, d7, d30),
    env.DB.prepare("SELECT status, COUNT(*) AS n FROM licenses GROUP BY status"),
    env.DB.prepare("SELECT plan, COUNT(*) AS n FROM licenses GROUP BY plan"),
    env.DB.prepare(
      `SELECT
         (SELECT COUNT(*) FROM licenses WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at BETWEEN ?1 AND ?2) AS active_expiring,
         (SELECT COUNT(*) FROM licenses WHERE status = 'unused' AND redeem_by IS NOT NULL AND redeem_by BETWEEN ?1 AND ?2) AS unredeemed_expiring`,
    ).bind(now, now + 7 * DAY),
    env.DB.prepare(
      `SELECT COALESCE(app_version,'unknown') AS version, COUNT(*) AS n FROM devices
       WHERE released_at IS NULL AND last_seen >= ?1 AND license_id IN (SELECT id FROM licenses WHERE status NOT IN ('revoked','expired')) GROUP BY 1 ORDER BY n DESC LIMIT 20`,
    ).bind(d30),
    env.DB.prepare(
      `SELECT COALESCE(country,'??') AS country, COUNT(*) AS n FROM devices
       WHERE released_at IS NULL AND last_seen >= ?1 AND license_id IN (SELECT id FROM licenses WHERE status NOT IN ('revoked','expired')) GROUP BY 1 ORDER BY n DESC LIMIT 20`,
    ).bind(d30),
    env.DB.prepare(
      `SELECT COUNT(*) AS opted_in_licenses,
         COALESCE(SUM(json_extract(usage_json,'$.leads_total')),0) AS leads_total,
         COALESCE(SUM(json_extract(usage_json,'$.projects_count')),0) AS projects
       FROM licenses WHERE stats_opt_in = 1 AND status = 'active'`,
    ),
    env.DB.prepare(
      "SELECT COALESCE(SUM(leads_added),0) AS leads, COALESCE(SUM(messages_sent),0) AS sent, COALESCE(SUM(messages_failed),0) AS failed FROM usage_daily WHERE day >= ?1",
    ).bind(day7),
    env.DB.prepare(
      "SELECT COALESCE(SUM(leads_added),0) AS leads, COALESCE(SUM(messages_sent),0) AS sent, COALESCE(SUM(messages_failed),0) AS failed FROM usage_daily WHERE day >= ?1",
    ).bind(day30),
    env.DB.prepare(
      `SELECT l.id, l.key_hint, l.plan, l.customer_name, a.ts, a.country, a.app_version
       FROM activation_log a JOIN licenses l ON l.id = a.license_id
       WHERE a.event = 'activate' AND a.result = 'ok' ORDER BY a.id DESC LIMIT 8`,
    ),
    env.DB.prepare("SELECT COALESCE(SUM(messages_sent),0) AS sent_all FROM usage_daily"),
  ]);
  const status: Record<string, number> = { unused: 0, active: 0, revoked: 0, expired: 0 };
  for (const r of byStatus.results as any[]) status[r.status] = r.n;
  const plan: Record<string, number> = { week: 0, year: 0, lifetime: 0, custom: 0 };
  for (const r of byPlan.results as any[]) plan[r.plan] = r.n;
  const ex = (expiring.results as any[])[0];
  const d = (devs.results as any[])[0];
  const u = (usage.results as any[])[0];
  return {
    server_time: now,
    devices: { total: d.total, active_24h: d.d24, active_7d: d.d7, active_30d: d.d30 },
    licenses: {
      total: Object.values(status).reduce((a, b) => a + b, 0),
      by_status: status,
      by_plan: plan,
      unredeemed: status.unused,
      expiring_soon: ex.active_expiring + ex.unredeemed_expiring,
      expiring_active: ex.active_expiring,
      expiring_unredeemed: ex.unredeemed_expiring,
    },
    versions: versions.results,
    countries: countries.results,
    usage: {
      opted_in_licenses: u.opted_in_licenses,
      leads_total: u.leads_total,
      projects: u.projects,
      messages_sent_all: (total.results as any[])[0].sent_all,
      last_7d: (agg7.results as any[])[0],
      last_30d: (agg30.results as any[])[0],
    },
    recent_activations: recent.results,
  };
}

export async function series(env: Env, now: number, days: number) {
  days = Math.max(7, Math.min(90, days));
  const first = dayString(now - (days - 1) * DAY);
  const lookback = dayString(now - (days + 29) * DAY);
  const [rows, roll, acts] = await env.DB.batch([
    env.DB.prepare("SELECT day, device_id FROM usage_daily WHERE day >= ?1").bind(lookback),
    env.DB.prepare(
      `SELECT day, COALESCE(SUM(launches),0) AS launches, COALESCE(SUM(leads_added),0) AS leads_added,
         COALESCE(SUM(messages_sent),0) AS messages_sent, COALESCE(SUM(messages_failed),0) AS messages_failed
       FROM usage_daily WHERE day >= ?1 GROUP BY day`,
    ).bind(first),
    env.DB.prepare(
      `SELECT date(ts,'unixepoch') AS day, COUNT(*) AS n FROM activation_log
       WHERE event = 'activate' AND result = 'ok' AND ts >= ?1 GROUP BY 1`,
    ).bind(now - days * DAY),
  ]);
  const perDay = new Map<string, Set<number>>();
  for (const r of rows.results as any[]) {
    let s = perDay.get(r.day);
    if (!s) perDay.set(r.day, (s = new Set()));
    s.add(r.device_id);
  }
  const rollMap = new Map((roll.results as any[]).map((r) => [r.day, r]));
  const actMap = new Map((acts.results as any[]).map((r) => [r.day, r.n]));
  const out = [];
  for (let i = days - 1; i >= 0; i--) {
    const ts = now - i * DAY;
    const day = dayString(ts);
    const union = (span: number) => {
      const u = new Set<number>();
      for (let k = 0; k < span; k++) for (const id of perDay.get(dayString(ts - k * DAY)) ?? []) u.add(id);
      return u.size;
    };
    const r: any = rollMap.get(day) ?? {};
    out.push({
      day,
      dau: perDay.get(day)?.size ?? 0,
      wau: union(7),
      mau: union(30),
      launches: r.launches ?? 0,
      leads_added: r.leads_added ?? 0,
      messages_sent: r.messages_sent ?? 0,
      messages_failed: r.messages_failed ?? 0,
      activations: actMap.get(day) ?? 0,
    });
  }
  return { days, series: out };
}

export async function heavyUsers(env: Env, now: number, limit = 20) {
  const r = await env.DB.prepare(
    `SELECT u.license_id AS id, l.key_hint, l.plan, l.customer_name, l.app_version, l.last_country AS country,
       SUM(u.leads_added) AS leads_added, SUM(u.messages_sent) AS messages_sent, SUM(u.launches) AS launches,
       COUNT(*) AS active_days
     FROM usage_daily u JOIN licenses l ON l.id = u.license_id
     WHERE u.day >= ?1 AND u.opted_in = 1
     GROUP BY u.license_id
     ORDER BY (SUM(u.leads_added) + SUM(u.messages_sent)) DESC LIMIT ?2`,
  )
    .bind(dayString(now - 30 * DAY), Math.min(100, limit))
    .all();
  return { users: r.results };
}

export async function deviceList(env: Env, now: number, window: string, limit: number, offset: number, includeInactive = false) {
  const live = includeInactive ? "" : " AND l.status NOT IN ('revoked','expired')";
  const span = window === "24h" ? DAY : window === "7d" ? 7 * DAY : window === "30d" ? 30 * DAY : null;
  const where = (span ? "d.released_at IS NULL AND d.last_seen >= ?1" : "d.released_at IS NULL") + live;
  const stmt = env.DB.prepare(
    `SELECT d.id, d.license_id, d.first_seen, d.last_seen, d.country, d.app_version, d.os, l.key_hint, l.plan,
       l.status, l.customer_name, l.stats_opt_in, l.usage_json, substr(d.machine_hash,1,10) AS machine_short
     FROM devices d JOIN licenses l ON l.id = d.license_id
     WHERE ${where} ORDER BY d.last_seen DESC LIMIT ${span ? "?2 OFFSET ?3" : "?1 OFFSET ?2"}`,
  );
  const r = await (span ? stmt.bind(now - span, limit, offset) : stmt.bind(limit, offset)).all();
  const cnt = await (span
    ? env.DB.prepare("SELECT COUNT(*) AS n FROM devices d JOIN licenses l ON l.id = d.license_id WHERE d.released_at IS NULL AND d.last_seen >= ?1" + live).bind(now - span)
    : env.DB.prepare("SELECT COUNT(*) AS n FROM devices d JOIN licenses l ON l.id = d.license_id WHERE d.released_at IS NULL" + live)
  ).first<{ n: number }>();
  const devices = (r.results as any[]).map((x) => {
    let usage = null;
    try {
      usage = x.usage_json ? JSON.parse(x.usage_json) : null;
    } catch {}
    const { usage_json, ...rest } = x;
    return { ...rest, usage };
  });
  return { total: cnt?.n ?? 0, devices };
}
