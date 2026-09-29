import { Hono } from "hono";
import type { Env } from "../types";
import { razorpayConfigured } from "../razorpay";
import { json } from "../util";

const plans = new Hono<{ Bindings: Env }>();

/**
 * GET /api/plans -- public (no session). Everything here is read from admin-configured rows; nothing is
 * defaulted or invented. Only plans the admin marked visible AND active are returned, and only active
 * features/metrics. price_display null => the page shows "Contact us". A limit row with limit_value null is
 * an explicit admin choice of "unlimited"; a metric with no row for a plan is simply not listed (not granted).
 */
plans.get("/", async (c) => {
  const env = c.env;
  const planRows = await env.DB.prepare(
    `SELECT id, name, description, price_display, billing_period, trial_days, razorpay_plan_id, billing_cycles
     FROM plans WHERE visible = 1 AND active = 1 ORDER BY created_at ASC`,
  ).all<{
    id: string;
    name: string;
    description: string;
    price_display: string | null;
    billing_period: string;
    trial_days: number;
    razorpay_plan_id: string | null;
    billing_cycles: number | null;
  }>();

  const featureRows = await env.DB.prepare(
    `SELECT pf.plan_id AS plan_id, f.key AS key, f.title AS title, f.description AS description
     FROM plan_features pf JOIN features f ON f.key = pf.feature_key
     WHERE pf.enabled = 1 AND f.active = 1 ORDER BY f.title ASC`,
  ).all<{ plan_id: string; key: string; title: string; description: string }>();

  const limitRows = await env.DB.prepare(
    `SELECT pl.plan_id AS plan_id, m.key AS key, m.title AS title, m.unit AS unit, m.reset_period AS reset_period,
            pl.limit_value AS limit_value
     FROM plan_limits pl JOIN usage_metrics m ON m.key = pl.metric_key
     WHERE m.active = 1 ORDER BY m.title ASC`,
  ).all<{ plan_id: string; key: string; title: string; unit: string; reset_period: string; limit_value: number | null }>();

  const out = (planRows.results ?? []).map((p) => ({
    id: p.id,
    name: p.name,
    description: p.description,
    price_display: p.price_display,
    billing_period: p.billing_period,
    trial_days: p.trial_days,
    checkout_ready: razorpayConfigured(env) && !!p.razorpay_plan_id && !!p.billing_cycles,
    features: (featureRows.results ?? [])
      .filter((f) => f.plan_id === p.id)
      .map(({ key, title, description }) => ({ key, title, description })),
    limits: (limitRows.results ?? [])
      .filter((l) => l.plan_id === p.id)
      .map(({ key, title, unit, reset_period, limit_value }) => ({ key, title, unit, reset_period, limit_value })),
  }));

  return json({ plans: out });
});

export default plans;
