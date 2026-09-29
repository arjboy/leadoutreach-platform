import { Hono } from "hono";
import { canManage, readBody, wsIdOf, wsRouter } from "../gate";
import { cancelSubscription, createSubscription, razorpayConfigured, verifyCheckoutSignature, verifyWebhookSignature } from "../razorpay";
import type { Env } from "../types";
import { json, log } from "../util";

export const billing = wsRouter();

billing.get("/status", async (c) => {
  const sub = await c.env.DB.prepare(`SELECT status, plan_id, provider, provider_subscription_id, current_period_end FROM workspace_subscriptions WHERE workspace_id = ?1`)
    .bind(wsIdOf(c))
    .first();
  return json({ checkout_available: razorpayConfigured(c.env), key_id: c.env.RAZORPAY_KEY_ID ?? null, subscription: sub ?? { status: "none" } });
});

// POST /checkout { plan_id } -- creates a Razorpay subscription. Does NOT activate anything: only the verified webhook does.
billing.post("/checkout", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can subscribe" }, 403);
  if (!razorpayConfigured(c.env)) return json({ error: "Online payments aren't enabled yet", code: "payments_not_configured" }, 503);
  const body = await readBody(c);
  const planId = typeof body?.plan_id === "string" ? body.plan_id : "";
  const plan = await c.env.DB.prepare(`SELECT id, razorpay_plan_id, billing_cycles FROM plans WHERE id = ?1 AND active = 1 AND visible = 1`)
    .bind(planId)
    .first<{ id: string; razorpay_plan_id: string | null; billing_cycles: number | null }>();
  if (!plan) return json({ error: "Plan not found" }, 404);
  if (!plan.razorpay_plan_id || !plan.billing_cycles) return json({ error: "This plan isn't available for online checkout yet", code: "plan_not_configured" }, 409);
  const existing = await c.env.DB.prepare(`SELECT status FROM workspace_subscriptions WHERE workspace_id = ?1`).bind(wsIdOf(c)).first<{ status: string }>();
  if (existing && (existing.status === "active" || existing.status === "trial")) return json({ error: "This workspace already has an active subscription" }, 409);

  const r = await createSubscription(c.env, plan.razorpay_plan_id, plan.billing_cycles, wsIdOf(c));
  if (!r.ok || !r.data?.id) {
    log("warn", "razorpay create subscription failed", { status: r.status });
    return json({ error: "Couldn't start checkout. Please try again.", code: "provider_error" }, 502);
  }
  const now = new Date().toISOString();
  // Status stays whatever it was (none/cancelled/...) until the webhook confirms payment.
  await c.env.DB.prepare(
    `INSERT INTO workspace_subscriptions (workspace_id, plan_id, status, created_at, updated_at, provider, provider_subscription_id)
     VALUES (?1, ?2, 'none', ?3, ?3, 'razorpay', ?4)
     ON CONFLICT(workspace_id) DO UPDATE SET plan_id = ?2, provider = 'razorpay', provider_subscription_id = ?4, updated_at = ?3`,
  )
    .bind(wsIdOf(c), plan.id, now, r.data.id)
    .run();
  return json({ subscription_id: r.data.id, short_url: r.data.short_url ?? null, key_id: c.env.RAZORPAY_KEY_ID });
});

// POST /confirm { payment_id, subscription_id, signature } -- verifies Razorpay's checkout callback signature so the UI can say
// "payment received, activating". It never activates the plan itself.
billing.post("/confirm", async (c) => {
  const body = await readBody(c);
  const pid = String(body?.payment_id ?? "");
  const sid = String(body?.subscription_id ?? "");
  const sig = String(body?.signature ?? "");
  const own = await c.env.DB.prepare(`SELECT status FROM workspace_subscriptions WHERE workspace_id = ?1 AND provider_subscription_id = ?2`).bind(wsIdOf(c), sid).first<{ status: string }>();
  if (!own) return json({ error: "Unknown subscription" }, 404);
  const valid = await verifyCheckoutSignature(c.env, pid, sid, sig);
  if (!valid) return json({ error: "Payment signature could not be verified" }, 400);
  return json({ verified: true, activated: own.status === "active", note: "Your plan activates as soon as Razorpay confirms the payment." });
});

billing.post("/cancel", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can cancel" }, 403);
  const sub = await c.env.DB.prepare(`SELECT provider_subscription_id FROM workspace_subscriptions WHERE workspace_id = ?1 AND provider = 'razorpay'`).bind(wsIdOf(c)).first<{ provider_subscription_id: string | null }>();
  if (!sub?.provider_subscription_id) return json({ error: "No online subscription to cancel" }, 404);
  if (!razorpayConfigured(c.env)) return json({ error: "Online payments aren't configured" }, 503);
  const r = await cancelSubscription(c.env, sub.provider_subscription_id, true);
  if (!r.ok) return json({ error: "Couldn't cancel. Please try again or contact support." }, 502);
  return json({ ok: true, note: "Cancellation takes effect at the end of the current billing cycle; you'll be marked cancelled when Razorpay confirms." });
});

// ---- webhook (public, signature-verified) ----
export const razorpayWebhook = new Hono<{ Bindings: Env }>();

const STATUS_BY_EVENT: Record<string, string> = {
  "subscription.activated": "active",
  "subscription.charged": "active",
  "subscription.resumed": "active",
  "subscription.pending": "past_due",
  "subscription.halted": "past_due",
  "subscription.paused": "past_due",
  "subscription.cancelled": "cancelled",
  "subscription.completed": "expired",
  "subscription.expired": "expired",
};

razorpayWebhook.post("/", async (c) => {
  const raw = await c.req.text();
  if (!(await verifyWebhookSignature(c.env, raw, c.req.header("x-razorpay-signature") ?? null))) {
    return json({ error: "Invalid signature" }, 400);
  }
  let payload: any;
  try {
    payload = JSON.parse(raw);
  } catch {
    return json({ error: "Invalid body" }, 400);
  }
  const eventId = c.req.header("x-razorpay-event-id") ?? "";
  const event = String(payload?.event ?? "");
  if (eventId) {
    const seen = await c.env.DB.prepare(`INSERT OR IGNORE INTO billing_events (id, event, received_at) VALUES (?1, ?2, ?3)`).bind(eventId, event, new Date().toISOString()).run();
    if (!seen.meta.changes) return json({ ok: true, duplicate: true });
  }
  const status = STATUS_BY_EVENT[event];
  const sub = payload?.payload?.subscription?.entity;
  if (!status || !sub?.id) return json({ ok: true, ignored: true });
  // Match strictly on the subscription id we stored at checkout (never on client-supplied notes).
  const periodEnd = typeof sub.current_end === "number" ? new Date(sub.current_end * 1000).toISOString() : null;
  const res = await c.env.DB.prepare(
    `UPDATE workspace_subscriptions SET status = ?2, current_period_end = COALESCE(?3, current_period_end), updated_at = ?4 WHERE provider_subscription_id = ?1`,
  )
    .bind(sub.id, status, periodEnd, new Date().toISOString())
    .run();
  if (!res.meta.changes) log("warn", "razorpay webhook for unknown subscription", { event });
  return json({ ok: true });
});
