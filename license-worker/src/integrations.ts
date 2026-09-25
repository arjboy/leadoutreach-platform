import { shortHash } from "./keys";
import { processOrder } from "./orders";
import type { OrderEvent, OrderItem, OrderResult } from "./orders";
import { hit } from "./ratelimit";
import type { Env } from "./types";
import { b64encode, ctEqual, json, log, nowSec, readTextCapped, toHex, utf8 } from "./util";

export const MAX_HOOK_BODY = 256 * 1024;
export const TIMESTAMP_TOLERANCE = 300; // seconds, generic + Stripe

export type Provider = "generic" | "shopify" | "woocommerce" | "stripe" | "razorpay";
export const PROVIDERS: { id: Provider; path: string; secret: keyof Env; label: string }[] = [
  { id: "generic", path: "order", secret: "WEBHOOK_SECRET", label: "Generic (signed JSON)" },
  { id: "shopify", path: "shopify", secret: "SHOPIFY_WEBHOOK_SECRET", label: "Shopify" },
  { id: "woocommerce", path: "woocommerce", secret: "WOOCOMMERCE_WEBHOOK_SECRET", label: "WooCommerce" },
  { id: "stripe", path: "stripe", secret: "STRIPE_WEBHOOK_SECRET", label: "Stripe" },
  { id: "razorpay", path: "razorpay", secret: "RAZORPAY_WEBHOOK_SECRET", label: "Razorpay" },
];

export const secretFor = (env: Env, p: Provider): string => {
  const def = PROVIDERS.find((x) => x.id === p)!;
  const v = env[def.secret];
  return typeof v === "string" ? v : "";
};
export const providerEnabled = (env: Env, p: Provider) => secretFor(env, p).length > 0;

// ------------------------------------------------------------------ crypto

export async function hmac(secret: string, data: string): Promise<Uint8Array> {
  const k = await crypto.subtle.importKey("raw", utf8(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, utf8(data)));
}
export const hmacHex = async (s: string, d: string) => toHex(await hmac(s, d));
export const hmacB64 = async (s: string, d: string) => b64encode(await hmac(s, d));
export async function sha256Hex(s: string): Promise<string> {
  return toHex(new Uint8Array(await crypto.subtle.digest("SHA-256", utf8(s))));
}

export class HookError extends Error {
  constructor(public status: number, public code: string, message?: string) {
    super(message ?? code);
  }
}

/** Throws HookError(401) unless the request is authentic for this provider. */
export async function verifySignature(p: Provider, secret: string, headers: Headers, raw: string, now = nowSec()): Promise<void> {
  const bad = (code = "bad_signature") => new HookError(401, code, "Signature verification failed");
  switch (p) {
    case "generic": {
      const sig = (headers.get("x-signature") || "").trim().toLowerCase();
      let ts = Number(headers.get("x-timestamp") || "");
      if (!Number.isFinite(ts) || ts <= 0) throw bad("bad_timestamp");
      if (ts > 1e12) ts = Math.floor(ts / 1000);
      if (Math.abs(now - ts) > TIMESTAMP_TOLERANCE) throw bad("stale_timestamp");
      if (!sig || !ctEqual(sig, await hmacHex(secret, raw))) throw bad();
      return;
    }
    case "shopify": {
      const sig = (headers.get("x-shopify-hmac-sha256") || "").trim();
      if (!sig || !ctEqual(sig, await hmacB64(secret, raw))) throw bad();
      return;
    }
    case "woocommerce": {
      const sig = (headers.get("x-wc-webhook-signature") || "").trim();
      if (!sig || !ctEqual(sig, await hmacB64(secret, raw))) throw bad();
      return;
    }
    case "razorpay": {
      const sig = (headers.get("x-razorpay-signature") || "").trim().toLowerCase();
      if (!sig || !ctEqual(sig, await hmacHex(secret, raw))) throw bad();
      return;
    }
    case "stripe": {
      const h = headers.get("stripe-signature") || "";
      let t = 0;
      const v1: string[] = [];
      for (const part of h.split(",")) {
        const [k, v] = part.split("=", 2).map((x) => (x ?? "").trim());
        if (k === "t") t = Number(v);
        else if (k === "v1" && v) v1.push(v.toLowerCase());
      }
      if (!t || !v1.length) throw bad();
      if (Math.abs(now - t) > TIMESTAMP_TOLERANCE) throw bad("stale_timestamp");
      const want = await hmacHex(secret, `${t}.${raw}`);
      let ok = false;
      for (const s of v1) if (ctEqual(s, want)) ok = true;
      if (!ok) throw bad();
      return;
    }
  }
}

// ------------------------------------------------------------------ adapters (parsed body -> events)

const str = (v: unknown, max = 200): string | null => (typeof v === "string" && v.trim() ? v.trim().slice(0, max) : v === undefined || v === null || typeof v === "object" ? null : String(v).slice(0, max));
const qty = (v: unknown): number => {
  const n = Math.floor(Number(v));
  return Number.isFinite(n) && n >= 1 ? Math.min(n, 1000) : 1;
};
const money = (minor: unknown): string | null => (typeof minor === "number" && Number.isFinite(minor) ? (minor / 100).toFixed(2) : null);
const fullName = (a?: any, b?: any) => [a, b].filter((x) => typeof x === "string" && x.trim()).join(" ").trim() || null;
const email = (v: unknown) => (typeof v === "string" && /^[^\s@<>"]{1,64}@[^\s@<>"]{1,190}\.[^\s@<>"]{2,24}$/.test(v.trim()) ? v.trim() : null);

type Draft = Omit<OrderEvent, "provider" | "raw_sha256">;
const draft = (o: Partial<Draft> & Pick<Draft, "kind">): Draft => ({
  order_id: null, customer_name: null, customer_email: null, items: [], amount: null, currency: null, external_ref: null, ...o,
});

export function parseGeneric(b: any): Draft[] {
  if (!b || typeof b !== "object") throw new HookError(400, "bad_request", "Body must be a JSON object");
  const order_id = str(b.order_id, 128);
  if (!order_id) throw new HookError(400, "bad_request", "order_id is required");
  const kindRaw = b.event === undefined ? "paid" : String(b.event);
  const kind = kindRaw === "refunded" || kindRaw === "cancelled" || kindRaw === "paid" ? kindRaw : null;
  if (!kind) throw new HookError(400, "bad_request", "event must be paid, refunded or cancelled");
  let items: OrderItem[] = [];
  if (Array.isArray(b.items)) items = b.items.slice(0, 50).map((x: any) => ({ sku: str(x?.sku, 100) ?? "", quantity: qty(x?.quantity) }));
  else if (b.sku !== undefined) items = [{ sku: str(b.sku, 100) ?? "", quantity: qty(b.quantity) }];
  const c = b.customer && typeof b.customer === "object" ? b.customer : {};
  return [
    draft({
      kind,
      order_id,
      customer_name: str(c.name ?? b.customer_name, 120),
      customer_email: email(c.email ?? b.customer_email),
      items,
      amount: str(b.amount, 32),
      currency: str(b.currency, 8),
      external_ref: str(b.external_ref, 128),
      test: b.test === true,
    }),
  ];
}

export function parseShopify(topic: string, o: any): Draft[] {
  if (!o || typeof o !== "object") throw new HookError(400, "bad_request");
  let kind: "paid" | "cancelled" | "refunded";
  if (topic === "orders/paid") kind = "paid";
  else if (topic === "orders/cancelled") kind = "cancelled";
  else if (topic === "orders/updated" && o.financial_status === "refunded") kind = "refunded";
  else return [];
  const cust = o.customer ?? {};
  const bill = o.billing_address ?? {};
  return [
    draft({
      kind,
      order_id: str(o.id, 64),
      customer_name: fullName(cust.first_name, cust.last_name) ?? str(bill.name, 120),
      customer_email: email(o.email ?? o.contact_email ?? cust.email),
      items: (Array.isArray(o.line_items) ? o.line_items : []).slice(0, 50).map((li: any) => ({ sku: str(li?.sku, 100) ?? "", quantity: qty(li?.quantity) })),
      amount: str(o.total_price, 32),
      currency: str(o.currency, 8),
    }),
  ];
}

export function parseWoo(o: any): Draft[] {
  if (!o || typeof o !== "object" || o.id === undefined) return [];
  const st = String(o.status || "");
  const kind = st === "processing" || st === "completed" ? "paid" : st === "refunded" ? "refunded" : st === "cancelled" ? "cancelled" : null;
  if (!kind) return [];
  const bill = o.billing ?? {};
  return [
    draft({
      kind,
      order_id: str(o.id, 64),
      customer_name: fullName(bill.first_name, bill.last_name),
      customer_email: email(bill.email),
      items: (Array.isArray(o.line_items) ? o.line_items : []).slice(0, 50).map((li: any) => ({ sku: str(li?.sku, 100) ?? "", quantity: qty(li?.quantity) })),
      amount: str(o.total, 32),
      currency: str(o.currency, 8),
    }),
  ];
}

export function parseStripe(ev: any): Draft[] {
  if (!ev || typeof ev !== "object" || typeof ev.type !== "string") throw new HookError(400, "bad_request");
  const obj = ev.data?.object ?? {};
  if (ev.type === "checkout.session.completed" || ev.type === "checkout.session.async_payment_succeeded") {
    if (obj.payment_status && obj.payment_status !== "paid" && obj.payment_status !== "no_payment_required") return [];
    let items: OrderItem[] = [];
    const li = obj.line_items?.data;
    if (Array.isArray(li) && li.length) {
      items = li.slice(0, 50).map((x: any) => ({ sku: str(x?.price?.metadata?.sku ?? x?.price?.lookup_key ?? x?.price?.product?.metadata?.sku, 100) ?? "", quantity: qty(x?.quantity) }));
    } else {
      items = [{ sku: str(obj.metadata?.sku, 100) ?? "", quantity: qty(obj.metadata?.quantity) }];
    }
    return [
      draft({
        kind: "paid",
        order_id: str(obj.id, 128),
        customer_name: str(obj.customer_details?.name, 120),
        customer_email: email(obj.customer_details?.email ?? obj.customer_email),
        items,
        amount: money(obj.amount_total),
        currency: str(obj.currency, 8)?.toUpperCase() ?? null,
        external_ref: str(obj.payment_intent, 128),
      }),
    ];
  }
  if (ev.type === "charge.refunded" && obj.refunded === true && obj.payment_intent) {
    return [draft({ kind: "refunded", order_id: null, external_ref: str(obj.payment_intent, 128) })];
  }
  return [];
}

export function parseRazorpay(ev: any): Draft[] {
  if (!ev || typeof ev !== "object" || typeof ev.event !== "string") throw new HookError(400, "bad_request");
  const pl = ev.payload ?? {};
  const pay = pl.payment?.entity ?? {};
  const ord = pl.order?.entity ?? {};
  if (ev.event === "order.paid" || ev.event === "payment.captured") {
    const notes = { ...(pay.notes && !Array.isArray(pay.notes) ? pay.notes : {}), ...(ord.notes && !Array.isArray(ord.notes) ? ord.notes : {}) };
    const orderId = ev.event === "order.paid" ? ord.id : pay.order_id || pay.id;
    return [
      draft({
        kind: "paid",
        order_id: str(orderId, 128),
        customer_name: str(notes.name ?? notes.customer_name, 120),
        customer_email: email(pay.email ?? notes.email),
        items: [{ sku: str(notes.sku, 100) ?? "", quantity: qty(notes.quantity) }],
        amount: money(ord.amount_paid ?? pay.amount),
        currency: str(ord.currency ?? pay.currency, 8),
        external_ref: str(pay.id, 128),
      }),
    ];
  }
  if ((ev.event === "payment.refunded" || ev.event === "refund.processed") && pay.id && pay.refund_status === "full") {
    return [draft({ kind: "refunded", order_id: null, external_ref: str(pay.id, 128) })];
  }
  return [];
}

// ------------------------------------------------------------------ endpoint

export const errJson = (status: number, code: string, message: string, headers: Record<string, string> = {}) =>
  json({ error: { code, message } }, status, headers);

/** Route /v1/integrations/{order|shopify|woocommerce|stripe|razorpay}. Answers 404 until the provider's secret is set. */
export async function handleIntegration(req: Request, env: Env, path: string, fetchImpl: typeof fetch = fetch): Promise<Response> {
  const name = path.slice("/v1/integrations/".length);
  const def = PROVIDERS.find((p) => p.path === name);
  if (!def || !providerEnabled(env, def.id)) return errJson(404, "not_found", "Not found");
  if (req.method !== "POST") return errJson(405, "method_not_allowed", "Use POST", { allow: "POST" });
  try {
    const ip = req.headers.get("cf-connecting-ip") || "unknown";
    const wait = await hit(env, "hook:" + (await shortHash(ip, env.KEY_HMAC_SECRET, "ip")), 60, Number(env.RATE_IP_PER_MIN) > 0 ? Math.max(120, Number(env.RATE_IP_PER_MIN)) : 120);
    if (wait) return errJson(429, "rate_limited", "Too many requests", { "retry-after": String(wait) });
    const raw = await readTextCapped(req, MAX_HOOK_BODY);
    if (raw === null) return errJson(413, "too_large", "Body too large");

    const secret = secretFor(env, def.id);
    await verifySignature(def.id, secret, req.headers, raw);

    let events: Draft[];
    let body: any = null;
    try {
      body = raw ? JSON.parse(raw) : null;
    } catch {
      body = null;
    }
    if (def.id === "woocommerce" && (body === null || typeof body !== "object")) {
      return json({ ok: true, ignored: "ping" }); // Woo's "webhook created" ping is form-encoded
    }
    if (body === null || typeof body !== "object") return errJson(400, "bad_request", "Body must be JSON");
    switch (def.id) {
      case "generic":
        events = parseGeneric(body);
        break;
      case "shopify":
        events = parseShopify(req.headers.get("x-shopify-topic") || "orders/paid", body);
        break;
      case "woocommerce":
        events = parseWoo(body);
        break;
      case "stripe":
        events = parseStripe(body);
        break;
      default:
        events = parseRazorpay(body);
    }
    const sha = await sha256Hex(raw); // the raw body itself is never stored or logged
    const results: OrderResult[] = [];
    for (const e of events) results.push(await processOrder(env, { ...e, provider: def.id, raw_sha256: sha }, fetchImpl));
    if (!events.length) return json({ ok: true, ignored: "event_not_handled" });
    return json({ ok: true, results: results.map((r) => ({ result: r.result, keys_issued: r.keys_issued })) });
  } catch (e) {
    if (e instanceof HookError) {
      log("info", "hook reject", { provider: def.id, code: e.code });
      return errJson(e.status, e.code, e.message);
    }
    log("error", "hook unhandled", { provider: def.id, err: String((e as Error)?.message ?? e) });
    return errJson(500, "server_error", "Unexpected server error"); // stores retry on non-2xx
  }
}

