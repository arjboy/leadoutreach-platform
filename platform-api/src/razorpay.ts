import type { Env } from "./types";
import { timingSafeEqualStr, utf8 } from "./util";

export const razorpayConfigured = (env: Env) => !!(env.RAZORPAY_KEY_ID && env.RAZORPAY_KEY_SECRET);

async function hmacHex(secret: string, message: string): Promise<string> {
  const key = await crypto.subtle.importKey("raw", utf8(secret) as BufferSource, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, utf8(message) as BufferSource));
  return Array.from(sig, (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Razorpay webhook signature: hex HMAC-SHA256 of the RAW body with the webhook secret. */
export async function verifyWebhookSignature(env: Env, rawBody: string, signature: string | null): Promise<boolean> {
  if (!env.RAZORPAY_WEBHOOK_SECRET || !signature) return false;
  return timingSafeEqualStr(await hmacHex(env.RAZORPAY_WEBHOOK_SECRET, rawBody), signature);
}

/** Checkout success-callback signature: HMAC(key_secret, payment_id + "|" + subscription_id). Informational only --
 * activation always waits for the webhook. */
export async function verifyCheckoutSignature(env: Env, paymentId: string, subscriptionId: string, signature: string): Promise<boolean> {
  if (!env.RAZORPAY_KEY_SECRET) return false;
  return timingSafeEqualStr(await hmacHex(env.RAZORPAY_KEY_SECRET, `${paymentId}|${subscriptionId}`), signature);
}

async function rzp(env: Env, path: string, body?: unknown): Promise<{ ok: boolean; status: number; data: any }> {
  const res = await fetch(`https://api.razorpay.com/v1${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { authorization: "Basic " + btoa(`${env.RAZORPAY_KEY_ID}:${env.RAZORPAY_KEY_SECRET}`), "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  return { ok: res.ok, status: res.status, data };
}

export const createSubscription = (env: Env, planId: string, totalCount: number, workspaceId: string) =>
  rzp(env, "/subscriptions", { plan_id: planId, total_count: totalCount, customer_notify: 1, notes: { workspace_id: workspaceId } });

export const cancelSubscription = (env: Env, subId: string, atCycleEnd: boolean) =>
  rzp(env, `/subscriptions/${subId}/cancel`, { cancel_at_cycle_end: atCycleEnd ? 1 : 0 });
