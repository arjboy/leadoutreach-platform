import type { Env } from "./types";

export interface Entitlements {
  /** Only keys with an explicit true/false somewhere in the chain (plan grant or workspace override). */
  features: Record<string, boolean>;
  /** null = unlimited. A key absent from this map means "not granted" (blocked), NOT unlimited. */
  limits: Record<string, number | null>;
}

interface SubscriptionRow {
  plan_id: string | null;
  status: string;
}

const ACTIVE_STATUSES = new Set(["trial", "active"]);

/**
 * Resolves a workspace's effective entitlements. Resolution order per feature/metric key:
 *   workspace override (if a row exists) > plan grant (only if the subscription is trial/active) > absent.
 * Absent means "not granted" -- a brand-new workspace with no plan and no overrides gets nothing, on
 * purpose (production default, unlike the desktop app's dev-convenience "unlimited when unconfigured").
 * Overrides are applied even when the workspace has no active subscription, so an admin can grant support/
 * testing access to a workspace whose plan is past_due/cancelled/expired/none.
 */
export async function resolveEntitlements(env: Env, workspaceId: string): Promise<Entitlements> {
  const features: Record<string, boolean> = {};
  const limits: Record<string, number | null> = {};

  const sub = await env.DB.prepare(`SELECT plan_id, status FROM workspace_subscriptions WHERE workspace_id = ?1`)
    .bind(workspaceId)
    .first<SubscriptionRow>();

  if (sub && sub.plan_id && ACTIVE_STATUSES.has(sub.status)) {
    const planFeatures = await env.DB.prepare(`SELECT feature_key, enabled FROM plan_features WHERE plan_id = ?1`)
      .bind(sub.plan_id)
      .all<{ feature_key: string; enabled: number }>();
    for (const row of planFeatures.results ?? []) {
      features[row.feature_key] = !!row.enabled;
    }

    const planLimits = await env.DB.prepare(`SELECT metric_key, limit_value FROM plan_limits WHERE plan_id = ?1`)
      .bind(sub.plan_id)
      .all<{ metric_key: string; limit_value: number | null }>();
    for (const row of planLimits.results ?? []) {
      limits[row.metric_key] = row.limit_value ?? null;
    }
  }

  const featureOverrides = await env.DB.prepare(
    `SELECT feature_key, enabled FROM workspace_feature_overrides WHERE workspace_id = ?1`,
  )
    .bind(workspaceId)
    .all<{ feature_key: string; enabled: number }>();
  for (const row of featureOverrides.results ?? []) {
    features[row.feature_key] = !!row.enabled;
  }

  const limitOverrides = await env.DB.prepare(
    `SELECT metric_key, limit_value FROM workspace_limit_overrides WHERE workspace_id = ?1`,
  )
    .bind(workspaceId)
    .all<{ metric_key: string; limit_value: number | null }>();
  for (const row of limitOverrides.results ?? []) {
    limits[row.metric_key] = row.limit_value ?? null;
  }

  return { features, limits };
}

/** Sums usage_events.amount for a workspace/metric since (inclusive of) periodStart. */
export async function usageSince(
  env: Env,
  workspaceId: string,
  metricKey: string,
  periodStart: string,
): Promise<number> {
  const row = await env.DB.prepare(
    `SELECT COALESCE(SUM(amount), 0) AS total FROM usage_events
     WHERE workspace_id = ?1 AND metric_key = ?2 AND ts >= ?3`,
  )
    .bind(workspaceId, metricKey, periodStart)
    .first<{ total: number }>();
  return row?.total ?? 0;
}

/**
 * Start of the current reset period as an ISO string, in UTC. "never" has no reset -- returns null,
 * meaning "sum all-time" to callers.
 */
export function currentPeriodStart(metric: { reset_period: "day" | "month" | "never" }, now: Date): string | null {
  if (metric.reset_period === "never") return null;
  if (metric.reset_period === "day") {
    return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate())).toISOString();
  }
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)).toISOString();
}

/** Inserts a usage_events row. amount defaults to 1. */
export async function recordUsage(env: Env, workspaceId: string, metricKey: string, amount = 1): Promise<void> {
  await env.DB.prepare(`INSERT INTO usage_events (workspace_id, metric_key, amount, ts) VALUES (?1, ?2, ?3, ?4)`)
    .bind(workspaceId, metricKey, amount, new Date().toISOString())
    .run();
}

/**
 * Resolves entitlements, checks the limit for metricKey, and ONLY records usage if allowed -- a blocked or
 * failed check never costs usage (mirrors license-worker's usage_meter.py principle). limits[key] undefined
 * -> not_entitled. limits[key] === null -> unlimited, always ok. Otherwise compares usageSince(...) for the
 * metric's current reset period against the limit.
 */
export async function checkAndRecordUsage(
  env: Env,
  workspaceId: string,
  metricKey: string,
  amount = 1,
): Promise<{ ok: boolean; reason?: "not_entitled" | "limit_reached" }> {
  const entitlements = await resolveEntitlements(env, workspaceId);
  const limit = entitlements.limits[metricKey];

  if (limit === undefined) {
    return { ok: false, reason: "not_entitled" };
  }

  if (limit === null) {
    await recordUsage(env, workspaceId, metricKey, amount);
    return { ok: true };
  }

  const metricRow = await env.DB.prepare(`SELECT reset_period FROM usage_metrics WHERE key = ?1`)
    .bind(metricKey)
    .first<{ reset_period: "day" | "month" | "never" }>();
  const resetPeriod = metricRow?.reset_period ?? "month";

  const periodStart = currentPeriodStart({ reset_period: resetPeriod }, new Date());
  const since = periodStart ?? "1970-01-01T00:00:00.000Z";
  const used = await usageSince(env, workspaceId, metricKey, since);

  if (used + amount > limit) {
    return { ok: false, reason: "limit_reached" };
  }

  await recordUsage(env, workspaceId, metricKey, amount);
  return { ok: true };
}

/**
 * Soft feature gate. An admin-defined feature is enforced through resolveEntitlements (override > plan >
 * absent = locked). A feature key the admin hasn't defined at all is treated as UNCONFIGURED and allowed --
 * nothing here decides on the business's behalf what is paid-only; defining the key in the admin panel is
 * what turns enforcement on.
 */
export async function featureAllowed(env: Env, workspaceId: string, featureKey: string): Promise<boolean> {
  const def = await env.DB.prepare(`SELECT active FROM features WHERE key = ?1`).bind(featureKey).first<{ active: number }>();
  if (!def || !def.active) return true;
  const ent = await resolveEntitlements(env, workspaceId);
  return ent.features[featureKey] === true;
}

/**
 * Soft usage meter. A metric the admin hasn't defined is unconfigured: allowed and not recorded. A defined
 * metric goes through checkAndRecordUsage (absent limit = not entitled, null = unlimited, N = capped).
 */
export async function meterIfConfigured(
  env: Env,
  workspaceId: string,
  metricKey: string,
  amount = 1,
): Promise<{ ok: boolean; reason?: "not_entitled" | "limit_reached" }> {
  const def = await env.DB.prepare(`SELECT active FROM usage_metrics WHERE key = ?1`).bind(metricKey).first<{ active: number }>();
  if (!def || !def.active) return { ok: true };
  return checkAndRecordUsage(env, workspaceId, metricKey, amount);
}
