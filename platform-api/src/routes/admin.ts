import { Hono } from "hono";
import { resolveEntitlements } from "../entitlements";
import type { AdminContext } from "../rbac";
import { requireAdmin } from "../rbac";
import type { Env } from "../types";
import { json, newId } from "../util";

type Vars = { admin: AdminContext };
const admin = new Hono<{ Bindings: Env; Variables: Vars }>();

// -------------------------------------------------------------------------------------------------
// Shared validation / helpers
// -------------------------------------------------------------------------------------------------

const KEY_RE = /^[a-z][a-z0-9_]{1,63}$/; // lowercase snake_case, matches feature/usage_metrics keys
const PLAN_ID_RE = /^plan_[0-9a-f]{24}$/; // shape produced by newId("plan")
const RESET_PERIODS = ["day", "month", "never"] as const;
const BILLING_PERIODS = ["month", "year", "lifetime", "custom"] as const;
const SUB_STATUSES = ["none", "trial", "active", "past_due", "cancelled", "expired"] as const;

type ResetPeriod = (typeof RESET_PERIODS)[number];
type BillingPeriod = (typeof BILLING_PERIODS)[number];
type SubStatus = (typeof SUB_STATUSES)[number];

async function readJson(req: Request): Promise<Record<string, unknown> | null> {
  try {
    const body = await req.json();
    return body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  } catch {
    return null;
  }
}

async function auditLog(env: Env, actorUserId: string, action: string, target: string, detail: unknown) {
  await env.DB.prepare(`INSERT INTO admin_audit (actor_user_id, action, target, detail, ts) VALUES (?1, ?2, ?3, ?4, ?5)`)
    .bind(actorUserId, action, target, typeof detail === "string" ? detail : JSON.stringify(detail ?? {}), new Date().toISOString())
    .run();
}

function pagination(c: import("hono").Context): { limit: number; offset: number } {
  const limitRaw = Number(c.req.query("limit"));
  const offsetRaw = Number(c.req.query("offset"));
  const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(Math.floor(limitRaw), 200) : 50;
  const offset = Number.isFinite(offsetRaw) && offsetRaw >= 0 ? Math.floor(offsetRaw) : 0;
  return { limit, offset };
}

// Every route under /api/admin/* requires an admin (or the one-time bootstrap promotion). See src/rbac.ts.
admin.use("*", async (c, next) => {
  const result = await requireAdmin(c.env, c.req.raw);
  if (result instanceof Response) return result;
  c.set("admin", result);
  await next();
});

// -------------------------------------------------------------------------------------------------
// Features
// -------------------------------------------------------------------------------------------------

admin.get("/features", async (c) => {
  const rows = await c.env.DB.prepare(`SELECT key, title, description, active, created_at FROM features ORDER BY key ASC`).all();
  return json({ features: rows.results ?? [] });
});

admin.post("/features", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  const key = typeof body.key === "string" ? body.key : "";
  if (!KEY_RE.test(key)) {
    return json({ error: "key must be lowercase snake_case, 2-64 characters, starting with a letter" }, 400);
  }
  const title = typeof body.title === "string" ? body.title.trim() : "";
  if (!title) return json({ error: "title is required" }, 400);
  if (title.length > 200) return json({ error: "title must be 200 characters or fewer" }, 400);
  const description = typeof body.description === "string" ? body.description.slice(0, 2000) : "";

  const existing = await env.DB.prepare(`SELECT key FROM features WHERE key = ?1`).bind(key).first();
  if (existing) return json({ error: "A feature with this key already exists" }, 400);

  const now = new Date().toISOString();
  await env.DB.prepare(`INSERT INTO features (key, title, description, active, created_at) VALUES (?1, ?2, ?3, 1, ?4)`)
    .bind(key, title, description, now)
    .run();

  await auditLog(env, ctx.user.id, "feature.create", key, { title });
  return json({ key, title, description, active: true, created_at: now }, 201);
});

admin.put("/features/:key", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const key = c.req.param("key");
  if (!KEY_RE.test(key)) return json({ error: "Invalid feature key" }, 400);

  const row = await env.DB.prepare(`SELECT key, title, description, active FROM features WHERE key = ?1`)
    .bind(key)
    .first<{ key: string; title: string; description: string; active: number }>();
  if (!row) return json({ error: "Feature not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let title = row.title;
  if ("title" in body) {
    if (typeof body.title !== "string" || !body.title.trim()) return json({ error: "title cannot be empty" }, 400);
    if (body.title.length > 200) return json({ error: "title must be 200 characters or fewer" }, 400);
    title = body.title.trim();
  }
  let description = row.description;
  if ("description" in body) {
    if (typeof body.description !== "string") return json({ error: "description must be a string" }, 400);
    description = body.description.slice(0, 2000);
  }
  let active = row.active;
  if ("active" in body) {
    if (typeof body.active !== "boolean") return json({ error: "active must be a boolean" }, 400);
    active = body.active ? 1 : 0;
  }

  await env.DB.prepare(`UPDATE features SET title = ?2, description = ?3, active = ?4 WHERE key = ?1`)
    .bind(key, title, description, active)
    .run();

  await auditLog(env, ctx.user.id, "feature.update", key, { title, active: !!active });
  return json({ key, title, description, active: !!active });
});

admin.delete("/features/:key", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const key = c.req.param("key");
  if (!KEY_RE.test(key)) return json({ error: "Invalid feature key" }, 400);

  const row = await env.DB.prepare(`SELECT key FROM features WHERE key = ?1`).bind(key).first();
  if (!row) return json({ error: "Feature not found" }, 404);

  await env.DB.prepare(`DELETE FROM features WHERE key = ?1`).bind(key).run();
  await auditLog(env, ctx.user.id, "feature.delete", key, {});
  return json({ ok: true });
});

// -------------------------------------------------------------------------------------------------
// Usage metrics
// -------------------------------------------------------------------------------------------------

admin.get("/usage-metrics", async (c) => {
  const rows = await c.env.DB.prepare(
    `SELECT key, title, unit, reset_period, active, created_at FROM usage_metrics ORDER BY key ASC`,
  ).all();
  return json({ usage_metrics: rows.results ?? [] });
});

admin.post("/usage-metrics", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  const key = typeof body.key === "string" ? body.key : "";
  if (!KEY_RE.test(key)) {
    return json({ error: "key must be lowercase snake_case, 2-64 characters, starting with a letter" }, 400);
  }
  const title = typeof body.title === "string" ? body.title.trim() : "";
  if (!title) return json({ error: "title is required" }, 400);
  if (title.length > 200) return json({ error: "title must be 200 characters or fewer" }, 400);
  const unit = typeof body.unit === "string" ? body.unit.slice(0, 40) : "";

  const resetPeriod = typeof body.reset_period === "string" ? body.reset_period : "month";
  if (!RESET_PERIODS.includes(resetPeriod as ResetPeriod)) {
    return json({ error: `reset_period must be one of: ${RESET_PERIODS.join(", ")}` }, 400);
  }

  const existing = await env.DB.prepare(`SELECT key FROM usage_metrics WHERE key = ?1`).bind(key).first();
  if (existing) return json({ error: "A usage metric with this key already exists" }, 400);

  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO usage_metrics (key, title, unit, reset_period, active, created_at) VALUES (?1, ?2, ?3, ?4, 1, ?5)`,
  )
    .bind(key, title, unit, resetPeriod, now)
    .run();

  await auditLog(env, ctx.user.id, "usage_metric.create", key, { title, reset_period: resetPeriod });
  return json({ key, title, unit, reset_period: resetPeriod, active: true, created_at: now }, 201);
});

admin.put("/usage-metrics/:key", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const key = c.req.param("key");
  if (!KEY_RE.test(key)) return json({ error: "Invalid usage metric key" }, 400);

  const row = await env.DB.prepare(`SELECT key, title, unit, reset_period, active FROM usage_metrics WHERE key = ?1`)
    .bind(key)
    .first<{ key: string; title: string; unit: string; reset_period: string; active: number }>();
  if (!row) return json({ error: "Usage metric not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let title = row.title;
  if ("title" in body) {
    if (typeof body.title !== "string" || !body.title.trim()) return json({ error: "title cannot be empty" }, 400);
    if (body.title.length > 200) return json({ error: "title must be 200 characters or fewer" }, 400);
    title = body.title.trim();
  }
  let unit = row.unit;
  if ("unit" in body) {
    if (typeof body.unit !== "string") return json({ error: "unit must be a string" }, 400);
    unit = body.unit.slice(0, 40);
  }
  let resetPeriod = row.reset_period;
  if ("reset_period" in body) {
    if (typeof body.reset_period !== "string" || !RESET_PERIODS.includes(body.reset_period as ResetPeriod)) {
      return json({ error: `reset_period must be one of: ${RESET_PERIODS.join(", ")}` }, 400);
    }
    resetPeriod = body.reset_period;
  }
  let active = row.active;
  if ("active" in body) {
    if (typeof body.active !== "boolean") return json({ error: "active must be a boolean" }, 400);
    active = body.active ? 1 : 0;
  }

  await env.DB.prepare(`UPDATE usage_metrics SET title = ?2, unit = ?3, reset_period = ?4, active = ?5 WHERE key = ?1`)
    .bind(key, title, unit, resetPeriod, active)
    .run();

  await auditLog(env, ctx.user.id, "usage_metric.update", key, { title, reset_period: resetPeriod, active: !!active });
  return json({ key, title, unit, reset_period: resetPeriod, active: !!active });
});

admin.delete("/usage-metrics/:key", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const key = c.req.param("key");
  if (!KEY_RE.test(key)) return json({ error: "Invalid usage metric key" }, 400);

  const row = await env.DB.prepare(`SELECT key FROM usage_metrics WHERE key = ?1`).bind(key).first();
  if (!row) return json({ error: "Usage metric not found" }, 404);

  await env.DB.prepare(`DELETE FROM usage_metrics WHERE key = ?1`).bind(key).run();
  await auditLog(env, ctx.user.id, "usage_metric.delete", key, {});
  return json({ ok: true });
});

// -------------------------------------------------------------------------------------------------
// Plans
// -------------------------------------------------------------------------------------------------

function planOut(p: {
  id: string;
  name: string;
  description: string;
  price_display: string | null;
  billing_period: string;
  trial_days: number;
  visible: number;
  active: number;
  razorpay_plan_id?: string | null;
  billing_cycles?: number | null;
  created_at: string;
  updated_at: string;
}) {
  return {
    id: p.id,
    name: p.name,
    description: p.description,
    price_display: p.price_display,
    billing_period: p.billing_period,
    trial_days: p.trial_days,
    visible: !!p.visible,
    active: !!p.active,
    razorpay_plan_id: p.razorpay_plan_id ?? null,
    billing_cycles: p.billing_cycles ?? null,
    created_at: p.created_at,
    updated_at: p.updated_at,
  };
}

admin.get("/plans", async (c) => {
  const rows = await c.env.DB.prepare(
    `SELECT id, name, description, price_display, billing_period, trial_days, visible, active, razorpay_plan_id, billing_cycles, created_at, updated_at
     FROM plans ORDER BY created_at ASC`,
  ).all();
  return json({ plans: (rows.results ?? []).map((r: any) => planOut(r)) });
});

// Not in the original sketch, but needed to see a plan's current feature/limit grants before editing them
// via the plans/:id/features and plans/:id/limits endpoints below.
admin.get("/plans/:id", async (c) => {
  const env = c.env;
  const id = c.req.param("id");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);

  const plan = await env.DB.prepare(
    `SELECT id, name, description, price_display, billing_period, trial_days, visible, active, razorpay_plan_id, billing_cycles, created_at, updated_at
     FROM plans WHERE id = ?1`,
  )
    .bind(id)
    .first();
  if (!plan) return json({ error: "Plan not found" }, 404);

  const features = await env.DB.prepare(`SELECT feature_key, enabled FROM plan_features WHERE plan_id = ?1`)
    .bind(id)
    .all<{ feature_key: string; enabled: number }>();
  const limits = await env.DB.prepare(`SELECT metric_key, limit_value FROM plan_limits WHERE plan_id = ?1`)
    .bind(id)
    .all<{ metric_key: string; limit_value: number | null }>();

  return json({
    plan: planOut(plan as any),
    features: Object.fromEntries((features.results ?? []).map((r) => [r.feature_key, !!r.enabled])),
    limits: Object.fromEntries((limits.results ?? []).map((r) => [r.metric_key, r.limit_value ?? null])),
  });
});

function validatePriceDisplay(body: Record<string, unknown>): { ok: true; value: string | null } | { ok: false; error: string } {
  if (body.price_display === undefined || body.price_display === null) return { ok: true, value: null };
  if (typeof body.price_display !== "string") return { ok: false, error: "price_display must be a string" };
  if (body.price_display.length > 80) return { ok: false, error: "price_display must be 80 characters or fewer" };
  return { ok: true, value: body.price_display };
}

admin.post("/plans", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  const name = typeof body.name === "string" ? body.name.trim() : "";
  if (!name) return json({ error: "name is required" }, 400);
  if (name.length > 200) return json({ error: "name must be 200 characters or fewer" }, 400);
  const description = typeof body.description === "string" ? body.description.slice(0, 2000) : "";

  const priceDisplayResult = validatePriceDisplay(body);
  if (!priceDisplayResult.ok) return json({ error: priceDisplayResult.error }, 400);

  const billingPeriod = typeof body.billing_period === "string" ? body.billing_period : "month";
  if (!BILLING_PERIODS.includes(billingPeriod as BillingPeriod)) {
    return json({ error: `billing_period must be one of: ${BILLING_PERIODS.join(", ")}` }, 400);
  }

  let trialDays = 0;
  if (body.trial_days !== undefined) {
    if (typeof body.trial_days !== "number" || !Number.isInteger(body.trial_days) || body.trial_days < 0) {
      return json({ error: "trial_days must be a non-negative integer" }, 400);
    }
    trialDays = body.trial_days;
  }

  if (body.visible !== undefined && typeof body.visible !== "boolean") {
    return json({ error: "visible must be a boolean" }, 400);
  }
  if (body.active !== undefined && typeof body.active !== "boolean") {
    return json({ error: "active must be a boolean" }, 400);
  }
  const visible = body.visible === undefined ? 1 : body.visible ? 1 : 0;
  const active = body.active === undefined ? 1 : body.active ? 1 : 0;

  const id = newId("plan");
  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO plans (id, name, description, price_display, billing_period, trial_days, visible, active, created_at, updated_at)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?9)`,
  )
    .bind(id, name, description, priceDisplayResult.value, billingPeriod, trialDays, visible, active, now)
    .run();

  await auditLog(env, ctx.user.id, "plan.create", id, { name, billing_period: billingPeriod, trial_days: trialDays });
  return json(
    planOut({
      id,
      name,
      description,
      price_display: priceDisplayResult.value,
      billing_period: billingPeriod,
      trial_days: trialDays,
      visible,
      active,
      created_at: now,
      updated_at: now,
    }),
    201,
  );
});

admin.put("/plans/:id", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);

  const row = await env.DB.prepare(
    `SELECT id, name, description, price_display, billing_period, trial_days, visible, active, razorpay_plan_id, billing_cycles, created_at FROM plans WHERE id = ?1`,
  )
    .bind(id)
    .first<{
      id: string;
      name: string;
      description: string;
      price_display: string | null;
      billing_period: string;
      trial_days: number;
      visible: number;
      active: number;
      created_at: string;
    }>();
  if (!row) return json({ error: "Plan not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let name = row.name;
  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim()) return json({ error: "name cannot be empty" }, 400);
    if (body.name.length > 200) return json({ error: "name must be 200 characters or fewer" }, 400);
    name = body.name.trim();
  }
  let description = row.description;
  if ("description" in body) {
    if (typeof body.description !== "string") return json({ error: "description must be a string" }, 400);
    description = body.description.slice(0, 2000);
  }
  let priceDisplay = row.price_display;
  if ("price_display" in body) {
    const result = validatePriceDisplay(body);
    if (!result.ok) return json({ error: result.error }, 400);
    priceDisplay = result.value;
  }
  let billingPeriod = row.billing_period;
  if ("billing_period" in body) {
    if (typeof body.billing_period !== "string" || !BILLING_PERIODS.includes(body.billing_period as BillingPeriod)) {
      return json({ error: `billing_period must be one of: ${BILLING_PERIODS.join(", ")}` }, 400);
    }
    billingPeriod = body.billing_period;
  }
  let trialDays = row.trial_days;
  if ("trial_days" in body) {
    if (typeof body.trial_days !== "number" || !Number.isInteger(body.trial_days) || body.trial_days < 0) {
      return json({ error: "trial_days must be a non-negative integer" }, 400);
    }
    trialDays = body.trial_days;
  }
  let visible = row.visible;
  if ("visible" in body) {
    if (typeof body.visible !== "boolean") return json({ error: "visible must be a boolean" }, 400);
    visible = body.visible ? 1 : 0;
  }
  let active = row.active;
  if ("active" in body) {
    if (typeof body.active !== "boolean") return json({ error: "active must be a boolean" }, 400);
    active = body.active ? 1 : 0;
  }

  let rzpPlan: string | null | undefined;
  if ("razorpay_plan_id" in body) {
    const v = body.razorpay_plan_id;
    if (v !== null && v !== "" && (typeof v !== "string" || !/^plan_[A-Za-z0-9]{6,40}$/.test(v))) return json({ error: "razorpay_plan_id must look like plan_XXXXXXXX (from your Razorpay dashboard), or empty" }, 400);
    rzpPlan = v ? (v as string) : null;
  }
  let cycles: number | null | undefined;
  if ("billing_cycles" in body) {
    const v = body.billing_cycles;
    if (v !== null && (typeof v !== "number" || !Number.isInteger(v) || v < 1 || v > 1200)) return json({ error: "billing_cycles must be a positive integer or null" }, 400);
    cycles = v as number | null;
  }

  const now = new Date().toISOString();
  if (rzpPlan !== undefined) await env.DB.prepare(`UPDATE plans SET razorpay_plan_id = ?2 WHERE id = ?1`).bind(id, rzpPlan).run();
  if (cycles !== undefined) await env.DB.prepare(`UPDATE plans SET billing_cycles = ?2 WHERE id = ?1`).bind(id, cycles).run();
  await env.DB.prepare(
    `UPDATE plans SET name = ?2, description = ?3, price_display = ?4, billing_period = ?5, trial_days = ?6,
       visible = ?7, active = ?8, updated_at = ?9 WHERE id = ?1`,
  )
    .bind(id, name, description, priceDisplay, billingPeriod, trialDays, visible, active, now)
    .run();

  await auditLog(env, ctx.user.id, "plan.update", id, { name, billing_period: billingPeriod, active: !!active });
  return json(
    planOut({
      id,
      name,
      description,
      price_display: priceDisplay,
      billing_period: billingPeriod,
      trial_days: trialDays,
      visible,
      active,
      razorpay_plan_id: rzpPlan === undefined ? (row as any).razorpay_plan_id : rzpPlan,
      billing_cycles: cycles === undefined ? (row as any).billing_cycles : cycles,
      created_at: row.created_at,
      updated_at: now,
    }),
  );
});

admin.delete("/plans/:id", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);

  const row = await env.DB.prepare(`SELECT id FROM plans WHERE id = ?1`).bind(id).first();
  if (!row) return json({ error: "Plan not found" }, 404);

  const inUse = await env.DB.prepare(`SELECT COUNT(*) AS c FROM workspace_subscriptions WHERE plan_id = ?1`)
    .bind(id)
    .first<{ c: number }>();
  if ((inUse?.c ?? 0) > 0) {
    return json({ error: "Cannot delete a plan that is assigned to one or more workspace subscriptions" }, 400);
  }

  await env.DB.prepare(`DELETE FROM plans WHERE id = ?1`).bind(id).run();
  await auditLog(env, ctx.user.id, "plan.delete", id, {});
  return json({ ok: true });
});

// --- plan <-> feature grants ---

admin.put("/plans/:id/features/:featureKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const featureKey = c.req.param("featureKey");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);
  if (!KEY_RE.test(featureKey)) return json({ error: "Invalid feature key" }, 400);

  const plan = await env.DB.prepare(`SELECT id FROM plans WHERE id = ?1`).bind(id).first();
  if (!plan) return json({ error: "Plan not found" }, 404);
  const feature = await env.DB.prepare(`SELECT key FROM features WHERE key = ?1`).bind(featureKey).first();
  if (!feature) return json({ error: "Feature not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body || typeof body.enabled !== "boolean") return json({ error: "enabled (boolean) is required" }, 400);

  await env.DB.prepare(
    `INSERT INTO plan_features (plan_id, feature_key, enabled) VALUES (?1, ?2, ?3)
     ON CONFLICT(plan_id, feature_key) DO UPDATE SET enabled = ?3`,
  )
    .bind(id, featureKey, body.enabled ? 1 : 0)
    .run();

  await auditLog(env, ctx.user.id, "plan.feature.set", `${id}:${featureKey}`, { enabled: body.enabled });
  return json({ plan_id: id, feature_key: featureKey, enabled: body.enabled });
});

admin.delete("/plans/:id/features/:featureKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const featureKey = c.req.param("featureKey");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);
  if (!KEY_RE.test(featureKey)) return json({ error: "Invalid feature key" }, 400);

  await env.DB.prepare(`DELETE FROM plan_features WHERE plan_id = ?1 AND feature_key = ?2`).bind(id, featureKey).run();
  await auditLog(env, ctx.user.id, "plan.feature.unset", `${id}:${featureKey}`, {});
  return json({ ok: true });
});

// --- plan <-> limit grants ---

function validateLimitBody(body: Record<string, unknown> | null): { ok: true; value: number | null } | { ok: false; error: string } {
  if (!body || !("limit" in body)) return { ok: false, error: "limit is required (a non-negative integer, or null for unlimited)" };
  const v = body.limit;
  if (v === null) return { ok: true, value: null };
  if (typeof v !== "number" || !Number.isInteger(v) || v < 0) {
    return { ok: false, error: "limit must be a non-negative integer, or null for unlimited" };
  }
  return { ok: true, value: v };
}

admin.put("/plans/:id/limits/:metricKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const metricKey = c.req.param("metricKey");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);
  if (!KEY_RE.test(metricKey)) return json({ error: "Invalid usage metric key" }, 400);

  const plan = await env.DB.prepare(`SELECT id FROM plans WHERE id = ?1`).bind(id).first();
  if (!plan) return json({ error: "Plan not found" }, 404);
  const metric = await env.DB.prepare(`SELECT key FROM usage_metrics WHERE key = ?1`).bind(metricKey).first();
  if (!metric) return json({ error: "Usage metric not found" }, 404);

  const body = await readJson(c.req.raw);
  const result = validateLimitBody(body);
  if (!result.ok) return json({ error: result.error }, 400);

  await env.DB.prepare(
    `INSERT INTO plan_limits (plan_id, metric_key, limit_value) VALUES (?1, ?2, ?3)
     ON CONFLICT(plan_id, metric_key) DO UPDATE SET limit_value = ?3`,
  )
    .bind(id, metricKey, result.value)
    .run();

  await auditLog(env, ctx.user.id, "plan.limit.set", `${id}:${metricKey}`, { limit: result.value });
  return json({ plan_id: id, metric_key: metricKey, limit: result.value });
});

admin.delete("/plans/:id/limits/:metricKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const metricKey = c.req.param("metricKey");
  if (!PLAN_ID_RE.test(id)) return json({ error: "Invalid plan id" }, 400);
  if (!KEY_RE.test(metricKey)) return json({ error: "Invalid usage metric key" }, 400);

  await env.DB.prepare(`DELETE FROM plan_limits WHERE plan_id = ?1 AND metric_key = ?2`).bind(id, metricKey).run();
  await auditLog(env, ctx.user.id, "plan.limit.unset", `${id}:${metricKey}`, {});
  return json({ ok: true });
});

// -------------------------------------------------------------------------------------------------
// Workspaces
// -------------------------------------------------------------------------------------------------

admin.get("/workspaces", async (c) => {
  const env = c.env;
  const { limit, offset } = pagination(c);

  const rows = await env.DB.prepare(
    `SELECT w.id AS id, w.name AS name, w.owner_user_id AS owner_user_id, w.created_at AS created_at,
            s.plan_id AS plan_id, s.status AS status
     FROM workspaces w
     LEFT JOIN workspace_subscriptions s ON s.workspace_id = w.id
     ORDER BY w.created_at ASC
     LIMIT ?1 OFFSET ?2`,
  )
    .bind(limit, offset)
    .all();
  const total = await env.DB.prepare(`SELECT COUNT(*) AS c FROM workspaces`).first<{ c: number }>();

  return json({ workspaces: rows.results ?? [], total: total?.c ?? 0, limit, offset });
});

admin.get("/workspaces/:id/entitlements", async (c) => {
  const env = c.env;
  const id = c.req.param("id");

  const workspace = await env.DB.prepare(`SELECT id FROM workspaces WHERE id = ?1`).bind(id).first();
  if (!workspace) return json({ error: "Workspace not found" }, 404);

  const entitlements = await resolveEntitlements(env, id);
  const subscription = await env.DB.prepare(`SELECT * FROM workspace_subscriptions WHERE workspace_id = ?1`).bind(id).first();
  const featureOverrides = await env.DB.prepare(
    `SELECT feature_key, enabled, note, created_at FROM workspace_feature_overrides WHERE workspace_id = ?1`,
  )
    .bind(id)
    .all();
  const limitOverrides = await env.DB.prepare(
    `SELECT metric_key, limit_value, note, created_at FROM workspace_limit_overrides WHERE workspace_id = ?1`,
  )
    .bind(id)
    .all();

  return json({
    entitlements,
    subscription: subscription ?? null,
    feature_overrides: featureOverrides.results ?? [],
    limit_overrides: limitOverrides.results ?? [],
  });
});

admin.put("/workspaces/:id/subscription", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");

  const workspace = await env.DB.prepare(`SELECT id FROM workspaces WHERE id = ?1`).bind(id).first();
  if (!workspace) return json({ error: "Workspace not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let planId: string | null = null;
  if (body.plan_id !== undefined && body.plan_id !== null) {
    if (typeof body.plan_id !== "string" || !PLAN_ID_RE.test(body.plan_id)) {
      return json({ error: "Invalid plan_id" }, 400);
    }
    const plan = await env.DB.prepare(`SELECT id FROM plans WHERE id = ?1`).bind(body.plan_id).first();
    if (!plan) return json({ error: "Plan not found" }, 400);
    planId = body.plan_id;
  }

  const status = typeof body.status === "string" ? body.status : "none";
  if (!SUB_STATUSES.includes(status as SubStatus)) {
    return json({ error: `status must be one of: ${SUB_STATUSES.join(", ")}` }, 400);
  }

  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO workspace_subscriptions (workspace_id, plan_id, status, trial_ends_at, current_period_end, created_at, updated_at)
     VALUES (?1, ?2, ?3, NULL, NULL, ?4, ?4)
     ON CONFLICT(workspace_id) DO UPDATE SET plan_id = ?2, status = ?3, updated_at = ?4`,
  )
    .bind(id, planId, status, now)
    .run();

  await auditLog(env, ctx.user.id, "workspace.subscription.set", id, { plan_id: planId, status });
  return json({ workspace_id: id, plan_id: planId, status });
});

// --- workspace feature overrides ---

admin.put("/workspaces/:id/overrides/features/:featureKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const featureKey = c.req.param("featureKey");
  if (!KEY_RE.test(featureKey)) return json({ error: "Invalid feature key" }, 400);

  const workspace = await env.DB.prepare(`SELECT id FROM workspaces WHERE id = ?1`).bind(id).first();
  if (!workspace) return json({ error: "Workspace not found" }, 404);
  const feature = await env.DB.prepare(`SELECT key FROM features WHERE key = ?1`).bind(featureKey).first();
  if (!feature) return json({ error: "Feature not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body || typeof body.enabled !== "boolean") return json({ error: "enabled (boolean) is required" }, 400);
  const note = typeof body.note === "string" ? body.note.slice(0, 500) : "";

  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO workspace_feature_overrides (workspace_id, feature_key, enabled, note, created_at)
     VALUES (?1, ?2, ?3, ?4, ?5)
     ON CONFLICT(workspace_id, feature_key) DO UPDATE SET enabled = ?3, note = ?4`,
  )
    .bind(id, featureKey, body.enabled ? 1 : 0, note, now)
    .run();

  await auditLog(env, ctx.user.id, "workspace.feature_override.set", `${id}:${featureKey}`, { enabled: body.enabled, note });
  return json({ workspace_id: id, feature_key: featureKey, enabled: body.enabled, note });
});

admin.delete("/workspaces/:id/overrides/features/:featureKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const featureKey = c.req.param("featureKey");
  if (!KEY_RE.test(featureKey)) return json({ error: "Invalid feature key" }, 400);

  await env.DB.prepare(`DELETE FROM workspace_feature_overrides WHERE workspace_id = ?1 AND feature_key = ?2`)
    .bind(id, featureKey)
    .run();
  await auditLog(env, ctx.user.id, "workspace.feature_override.unset", `${id}:${featureKey}`, {});
  return json({ ok: true });
});

// --- workspace limit overrides ---

admin.put("/workspaces/:id/overrides/limits/:metricKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const metricKey = c.req.param("metricKey");
  if (!KEY_RE.test(metricKey)) return json({ error: "Invalid usage metric key" }, 400);

  const workspace = await env.DB.prepare(`SELECT id FROM workspaces WHERE id = ?1`).bind(id).first();
  if (!workspace) return json({ error: "Workspace not found" }, 404);
  const metric = await env.DB.prepare(`SELECT key FROM usage_metrics WHERE key = ?1`).bind(metricKey).first();
  if (!metric) return json({ error: "Usage metric not found" }, 404);

  const body = await readJson(c.req.raw);
  const result = validateLimitBody(body);
  if (!result.ok) return json({ error: result.error }, 400);
  const note = typeof body?.note === "string" ? body.note.slice(0, 500) : "";

  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO workspace_limit_overrides (workspace_id, metric_key, limit_value, note, created_at)
     VALUES (?1, ?2, ?3, ?4, ?5)
     ON CONFLICT(workspace_id, metric_key) DO UPDATE SET limit_value = ?3, note = ?4`,
  )
    .bind(id, metricKey, result.value, note, now)
    .run();

  await auditLog(env, ctx.user.id, "workspace.limit_override.set", `${id}:${metricKey}`, { limit: result.value, note });
  return json({ workspace_id: id, metric_key: metricKey, limit: result.value, note });
});

admin.delete("/workspaces/:id/overrides/limits/:metricKey", async (c) => {
  const env = c.env;
  const ctx = c.get("admin");
  const id = c.req.param("id");
  const metricKey = c.req.param("metricKey");
  if (!KEY_RE.test(metricKey)) return json({ error: "Invalid usage metric key" }, 400);

  await env.DB.prepare(`DELETE FROM workspace_limit_overrides WHERE workspace_id = ?1 AND metric_key = ?2`)
    .bind(id, metricKey)
    .run();
  await auditLog(env, ctx.user.id, "workspace.limit_override.unset", `${id}:${metricKey}`, {});
  return json({ ok: true });
});

// -------------------------------------------------------------------------------------------------
// Overview + users
// -------------------------------------------------------------------------------------------------

admin.get("/overview", async (c) => {
  const db = c.env.DB;
  const one = async (sql: string) => (await db.prepare(sql).first<{ c: number }>())?.c ?? 0;
  const byStatus = await db.prepare(`SELECT COALESCE(s.status, 'none') AS status, COUNT(*) AS count FROM workspaces w LEFT JOIN workspace_subscriptions s ON s.workspace_id = w.id GROUP BY COALESCE(s.status, 'none')`).all();
  return json({
    users: await one(`SELECT COUNT(*) AS c FROM users`),
    admins: await one(`SELECT COUNT(*) AS c FROM users WHERE role != 'user'`),
    workspaces: await one(`SELECT COUNT(*) AS c FROM workspaces`),
    onboarded_workspaces: await one(`SELECT COUNT(*) AS c FROM workspace_profiles WHERE onboarding_completed_at IS NOT NULL`),
    leads: await one(`SELECT COUNT(*) AS c FROM leads`),
    plans: await one(`SELECT COUNT(*) AS c FROM plans`),
    workspaces_by_subscription_status: byStatus.results ?? [],
  });
});

admin.get("/users", async (c) => {
  const { limit, offset } = pagination(c);
  const q = (c.req.query("q") ?? "").trim().toLowerCase();
  const where = q ? `WHERE email_norm LIKE ?3 OR lower(name) LIKE ?3` : "";
  const binds = q ? [limit, offset, `%${q}%`] : [limit, offset];
  const rows = await c.env.DB.prepare(`SELECT id, email, name, role, email_verified, created_at FROM users ${where} ORDER BY created_at DESC LIMIT ?1 OFFSET ?2`).bind(...binds).all();
  const total = await c.env.DB.prepare(`SELECT COUNT(*) AS c FROM users ${q ? "WHERE email_norm LIKE ?1 OR lower(name) LIKE ?1" : ""}`).bind(...(q ? [`%${q}%`] : [])).first<{ c: number }>();
  return json({ users: rows.results ?? [], total: total?.c ?? 0, limit, offset });
});

// Only a super_admin can grant/revoke admin rights, and never on themselves.
admin.put("/users/:id/role", async (c) => {
  const ctx = c.get("admin");
  if (ctx.user.role !== "super_admin") return json({ error: "Only a super admin can change roles" }, 403);
  const id = c.req.param("id");
  if (id === ctx.user.id) return json({ error: "You can't change your own role" }, 400);
  const body = await readJson(c.req.raw);
  const role = typeof body?.role === "string" ? body.role : "";
  if (!["user", "admin", "super_admin"].includes(role)) return json({ error: "role must be user, admin or super_admin" }, 400);
  const res = await c.env.DB.prepare(`UPDATE users SET role = ?2, updated_at = ?3 WHERE id = ?1`).bind(id, role, new Date().toISOString()).run();
  if (!res.meta.changes) return json({ error: "User not found" }, 404);
  await auditLog(c.env, ctx.user.id, "user.role.set", id, { role });
  return json({ id, role });
});

// -------------------------------------------------------------------------------------------------
// Audit log
// -------------------------------------------------------------------------------------------------

admin.get("/audit", async (c) => {
  const env = c.env;
  const { limit, offset } = pagination(c);

  const rows = await env.DB.prepare(
    `SELECT a.id AS id, a.action AS action, a.target AS target, a.detail AS detail, a.ts AS ts,
            u.id AS actor_id, u.email AS actor_email, u.name AS actor_name
     FROM admin_audit a
     LEFT JOIN users u ON u.id = a.actor_user_id
     ORDER BY a.ts DESC, a.id DESC
     LIMIT ?1 OFFSET ?2`,
  )
    .bind(limit, offset)
    .all<{
      id: number;
      action: string;
      target: string;
      detail: string;
      ts: string;
      actor_id: string | null;
      actor_email: string | null;
      actor_name: string | null;
    }>();
  const total = await env.DB.prepare(`SELECT COUNT(*) AS c FROM admin_audit`).first<{ c: number }>();

  const entries = (rows.results ?? []).map((r) => ({
    id: r.id,
    action: r.action,
    target: r.target,
    detail: r.detail,
    ts: r.ts,
    actor: r.actor_id ? { id: r.actor_id, email: r.actor_email, name: r.actor_name } : null,
  }));

  return json({ audit: entries, total: total?.c ?? 0, limit, offset });
});

export default admin;
