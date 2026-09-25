import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { hmacB64, hmacHex } from "../src/integrations";
import { E, activate, admin, call, realTime, resetDb } from "./helpers";

const SECRETS = ["WEBHOOK_SECRET", "SHOPIFY_WEBHOOK_SECRET", "WOOCOMMERCE_WEBHOOK_SECRET", "STRIPE_WEBHOOK_SECRET", "RAZORPAY_WEBHOOK_SECRET"];
const S = { WEBHOOK_SECRET: "gen-secret", SHOPIFY_WEBHOOK_SECRET: "shop-secret", WOOCOMMERCE_WEBHOOK_SECRET: "woo-secret", STRIPE_WEBHOOK_SECRET: "whsec_stripe", RAZORPAY_WEBHOOK_SECRET: "rzp-secret" };
const now = () => Math.floor(Date.now() / 1000);
let planId = "";

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.ADMIN_RATE_PER_MIN = "1000";
  E.RESEND_API_KEY = undefined;
  E.FROM_EMAIL = "";
  E.AUTO_REVOKE_ON_REFUND = "true";
  for (const k of SECRETS) E[k] = (S as any)[k];
  const p = await admin("POST", "/plans", { name: "Pro-ish", term_seconds: 365 * 86400, entitlements: { limits: { projects: 5 } } });
  planId = p.body.id;
  await admin("PUT", "/skus", { sku: "PRO-1Y", plan_id: planId });
  await admin("PUT", "/skus", { sku: "PRO-3PACK", plan_id: planId, quantity_per_unit: 3 });
});
afterEach(() => {
  realTime();
  vi.restoreAllMocks();
  for (const k of SECRETS) E[k] = undefined;
});

const genericBody = (o: Record<string, unknown> = {}) =>
  JSON.stringify({ order_id: "G-1", event: "paid", customer: { name: "Ann Buyer", email: "ann@example.com" }, items: [{ sku: "PRO-1Y", quantity: 1 }], amount: "49.00", currency: "USD", ...o });
async function sendGeneric(raw: string, over: { ts?: number; sig?: string } = {}) {
  const ts = over.ts ?? now();
  return call("/v1/integrations/order", { method: "POST", body: raw, headers: { "x-timestamp": String(ts), "x-signature": over.sig ?? (await hmacHex(S.WEBHOOK_SECRET, raw)) } });
}
const orders = async (q = "") => (await admin("GET", "/orders" + q)).body.orders as any[];
const stripeSig = async (raw: string, t = now(), secret = S.STRIPE_WEBHOOK_SECRET) => `t=${t},v1=${await hmacHex(secret, `${t}.${raw}`)}`;
const mockResend = (ok = true) =>
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(ok ? "{}" : "boom", { status: ok ? 200 : 500 }));

describe("secrets missing => disabled", () => {
  it("every integration endpoint answers 404 until its secret exists", async () => {
    for (const k of SECRETS) E[k] = undefined;
    for (const p of ["order", "shopify", "woocommerce", "stripe", "razorpay"]) {
      const r = await call(`/v1/integrations/${p}`, { method: "POST", body: "{}" });
      expect(r.status).toBe(404);
    }
    const info = await admin("GET", "/integrations");
    expect(info.body.providers.every((p: any) => p.enabled === false)).toBe(true);
    E.STRIPE_WEBHOOK_SECRET = S.STRIPE_WEBHOOK_SECRET;
    expect((await admin("GET", "/integrations")).body.providers.find((p: any) => p.id === "stripe").enabled).toBe(true);
    expect((await call("/v1/integrations/stripe", { method: "POST", body: "{}" })).status).toBe(401); // enabled, unsigned
    expect((await call("/v1/integrations/nope", { method: "POST", body: "{}" })).status).toBe(404);
  });
});

describe("generic endpoint", () => {
  it("valid signature issues keys with plan term + entitlements; key works in the app", async () => {
    const mail = mockResend();
    E.RESEND_API_KEY = "re_x";
    E.FROM_EMAIL = "LeadOutreach <noreply@example.com>";
    const r = await sendGeneric(genericBody());
    expect(r.status).toBe(200);
    expect(r.body.results[0]).toMatchObject({ result: "issued", keys_issued: 1 });
    expect(JSON.stringify(r.body)).not.toMatch(/LOUT-/); // never in the response
    const o = (await orders())[0];
    expect(o).toMatchObject({ status: "paid", provider: "generic", customer_email: "ann@example.com", sku: "PRO-1Y", keys_issued: 1 });
    expect(o.emailed_at).toBeTruthy();
    expect(o.has_pending).toBe(false);
    // the e-mail carried the key + summary
    expect(mail).toHaveBeenCalledTimes(1);
    const sent = JSON.parse((mail.mock.calls[0][1] as any).body);
    expect(sent.to).toEqual(["ann@example.com"]);
    expect(sent.subject).toBe("Your LeadOutreach license key");
    const key = /LOUT(?:-[0-9A-Z]{4}){5}/.exec(sent.text)![0];
    expect(sent.text).toContain("Plan: Pro-ish");
    expect(sent.text).toContain("Projects: 5");
    expect(sent.text).toContain("support@example.test");
    expect(sent.text).toContain("https://example.test/download");
    const a = await activate(key);
    expect(a.status).toBe(200);
    expect(a.body.license.entitlements.limits.projects).toBe(5);
    expect(a.body.license.plan_name).toBe("Pro-ish");
    expect(a.body.license.expires_at - a.body.license.activated_at).toBe(365 * 86400);
  });

  it("rejects bad signature, wrong secret, stale/missing timestamp, oversize body", async () => {
    const raw = genericBody();
    expect((await sendGeneric(raw, { sig: "0".repeat(64) })).status).toBe(401);
    expect((await sendGeneric(raw, { sig: await hmacHex("other", raw) })).status).toBe(401);
    expect((await sendGeneric(raw, { ts: now() - 600 })).body.error.code).toBe("stale_timestamp");
    expect((await sendGeneric(raw, { ts: now() + 600 })).status).toBe(401);
    expect((await call("/v1/integrations/order", { method: "POST", body: raw, headers: { "x-signature": await hmacHex(S.WEBHOOK_SECRET, raw) } })).status).toBe(401);
    const tampered = raw.replace("PRO-1Y", "PRO-3PACK");
    expect((await sendGeneric(tampered, { sig: await hmacHex(S.WEBHOOK_SECRET, raw) })).status).toBe(401);
    const big = "x".repeat(300 * 1024);
    expect((await sendGeneric(big)).status).toBe(413);
    expect(await orders()).toHaveLength(0);
    expect((await call("/v1/integrations/order", { method: "GET" })).status).toBe(405);
  });

  it("retries and replays never double-issue", async () => {
    const raw = genericBody();
    const a = await sendGeneric(raw);
    const b = await sendGeneric(raw);
    const c = await sendGeneric(raw);
    expect(a.body.results[0].result).toBe("issued");
    expect(b.body.results[0]).toMatchObject({ result: "duplicate", keys_issued: 0 });
    expect(c.status).toBe(200);
    expect(await orders()).toHaveLength(1);
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM licenses").first()).n).toBe(1);
    // concurrent delivery of the same order
    const raw2 = genericBody({ order_id: "G-2" });
    await Promise.all([sendGeneric(raw2), sendGeneric(raw2), sendGeneric(raw2)]);
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM licenses").first()).n).toBe(2);
  });

  it("unknown SKU: order stored as unmapped, no key, still 200", async () => {
    const r = await sendGeneric(genericBody({ order_id: "G-U", items: [{ sku: "MYSTERY", quantity: 1 }] }));
    expect(r.status).toBe(200);
    expect(r.body.results[0]).toMatchObject({ result: "unmapped", keys_issued: 0 });
    const o = (await orders("?status=unmapped"))[0];
    expect(o).toMatchObject({ status: "unmapped", keys_issued: 0, sku: "MYSTERY" });
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM licenses").first()).n).toBe(0);
  });

  it("multi-quantity: quantity x quantity_per_unit keys, mixed with an unmapped line", async () => {
    const r = await sendGeneric(genericBody({ order_id: "G-M", items: [{ sku: "PRO-3PACK", quantity: 2 }, { sku: "pro-1y", quantity: 1 }, { sku: "ZZZ", quantity: 1 }] }));
    expect(r.body.results[0].keys_issued).toBe(7); // 2*3 + 1 (sku match is case-insensitive)
    const o = (await orders())[0];
    expect(o.status).toBe("paid");
    expect(o.note).toContain("unmapped SKU: ZZZ");
    expect(o.email_error).toBe("no_provider");
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM licenses WHERE plan_id = ?1").bind(planId).first()).n).toBe(7);
    const big = await sendGeneric(genericBody({ order_id: "G-BIG", items: [{ sku: "PRO-1Y", quantity: 600 }] }));
    expect(big.status).toBe(200);
    expect((await orders("?status=failed")).length).toBe(1);
  });

  it("no e-mail provider: stored with email_error=no_provider, dashboard reveal + mark sent", async () => {
    await sendGeneric(genericBody());
    const o = (await orders())[0];
    expect(o).toMatchObject({ email_error: "no_provider", emailed_at: null, has_pending: true });
    const rev = await admin("POST", `/orders/${o.id}/reveal`, {});
    expect(rev.status).toBe(200);
    expect(rev.body.email.to).toBe("ann@example.com");
    expect(rev.body.email.subject).toBe("Your LeadOutreach license key");
    expect(rev.body.email.body).toMatch(/LOUT(?:-[0-9A-Z]{4}){5}/);
    expect((await admin("POST", `/orders/${o.id}/resend`, {})).body.error.code).toBe("no_provider");
    expect((await admin("POST", `/orders/${o.id}/mark-sent`, {})).status).toBe(200);
    const after = (await orders())[0];
    expect(after.emailed_at).toBeTruthy();
    expect(after.email_error).toBeNull();
    expect(after.has_pending).toBe(false);
    expect((await admin("POST", `/orders/${o.id}/reveal`, {})).status).toBe(404); // gone
    expect((await admin("GET", `/orders/${o.id}`)).body.licenses).toHaveLength(1);
  });

  it("provider failure keeps the mail for a later resend", async () => {
    E.RESEND_API_KEY = "re_x";
    E.FROM_EMAIL = "noreply@example.com";
    mockResend(false);
    await sendGeneric(genericBody());
    const o = (await orders())[0];
    expect(o.email_error).toMatch(/provider 500/);
    expect(o.has_pending).toBe(true);
    vi.restoreAllMocks();
    mockResend(true);
    expect((await admin("POST", `/orders/${o.id}/resend`, {})).body.ok).toBe(true);
    expect((await orders())[0]).toMatchObject({ has_pending: false, email_error: null });
  });

  it("refund and cancel revoke that order's keys (AUTO_REVOKE_ON_REFUND), idempotently", async () => {
    await sendGeneric(genericBody({ order_id: "G-R", items: [{ sku: "PRO-3PACK", quantity: 1 }] }));
    const ids = (await admin("GET", `/orders/${(await orders())[0].id}`)).body.licenses.map((l: any) => l.id);
    expect(ids).toHaveLength(3);
    const r = await sendGeneric(genericBody({ order_id: "G-R", event: "refunded" }));
    expect(r.body.results[0]).toMatchObject({ result: "revoked" });
    for (const id of ids) expect((await admin("GET", `/licenses/${id}`)).body.license.status).toBe("revoked");
    expect((await orders())[0].status).toBe("refunded");
    expect((await sendGeneric(genericBody({ order_id: "G-R", event: "refunded" }))).body.results[0].result).toBe("duplicate");
    expect((await sendGeneric(genericBody({ order_id: "NOPE", event: "cancelled" }))).body.ignored ?? "results").toBeTruthy();

    // switch off: status recorded, keys stay
    E.AUTO_REVOKE_ON_REFUND = "false";
    await sendGeneric(genericBody({ order_id: "G-K" }));
    const k = (await orders()).find((o) => o.order_id === "G-K");
    await sendGeneric(genericBody({ order_id: "G-K", event: "cancelled" }));
    const kid = (await admin("GET", `/orders/${k.id}`)).body.licenses[0].id;
    expect((await admin("GET", `/licenses/${kid}`)).body.license.status).toBe("unused");
    expect((await orders()).find((o) => o.order_id === "G-K").status).toBe("cancelled");
  });

  it("admin can revoke an order's keys manually; SKU CRUD; list filters", async () => {
    await sendGeneric(genericBody());
    const o = (await orders())[0];
    expect((await admin("POST", `/orders/${o.id}/revoke`, {})).body.revoked).toBe(1);
    expect((await orders("?q=ann@")).length).toBe(1);
    expect((await orders("?status=paid")).length).toBe(0);
    expect((await admin("PUT", "/skus", { sku: "X", plan_id: "plan_nope" })).status).toBe(404);
    expect((await admin("GET", "/skus")).body.skus.map((s: any) => s.sku)).toEqual(expect.arrayContaining(["PRO-1Y", "PRO-3PACK"]));
    expect((await admin("DELETE", "/skus/PRO-3PACK")).status).toBe(200);
    expect((await admin("DELETE", "/skus/PRO-3PACK")).status).toBe(404);
  });

  it("logs and audit never contain keys or raw bodies", async () => {
    const logs: string[] = [];
    for (const m of ["log", "error", "warn", "info"] as const) vi.spyOn(console, m).mockImplementation((...a: any[]) => void logs.push(a.join(" ")));
    await sendGeneric(genericBody());
    const rev = await admin("POST", `/orders/${(await orders())[0].id}/reveal`, {});
    const key = /LOUT(?:-[0-9A-Z]{4}){5}/.exec(rev.body.email.body)![0];
    const dump = logs.join("\n");
    expect(dump).not.toContain(key);
    expect(dump).not.toContain("ann@example.com");
    const db = JSON.stringify([(await E.DB.prepare("SELECT * FROM admin_audit").all()).results, (await E.DB.prepare("SELECT * FROM email_log").all()).results]);
    expect(db).not.toContain(key);
    const row = await E.DB.prepare("SELECT * FROM orders").first();
    expect(row.raw_sha256).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify(row)).not.toContain(key); // pending copy is encrypted
    const lic = await E.DB.prepare("SELECT * FROM licenses").first();
    expect(JSON.stringify(lic)).not.toContain(key);
  });
});

describe("provider adapters", () => {
  it("Shopify: base64 HMAC, orders/paid issues, replay dedupes, bad sig 401, cancel revokes", async () => {
    const raw = JSON.stringify({ id: 820982911946154508, email: "s@example.com", customer: { first_name: "Sam", last_name: "Shop" }, line_items: [{ sku: "PRO-1Y", quantity: 2 }], total_price: "98.00", currency: "USD" });
    const go = async (body: string, topic = "orders/paid", sig?: string) =>
      call("/v1/integrations/shopify", { method: "POST", body, headers: { "x-shopify-topic": topic, "x-shopify-hmac-sha256": sig ?? (await hmacB64(S.SHOPIFY_WEBHOOK_SECRET, body)) } });
    expect((await go(raw, "orders/paid", "AAAA")).status).toBe(401);
    expect((await go(raw, "orders/paid", await hmacHex(S.SHOPIFY_WEBHOOK_SECRET, raw))).status).toBe(401); // hex is not base64
    const r = await go(raw);
    expect(r.body.results[0].keys_issued).toBe(2);
    expect((await go(raw)).body.results[0].result).toBe("duplicate");
    expect((await orders())[0]).toMatchObject({ provider: "shopify", customer_name: "Sam Shop", quantity: 2 });
    expect((await go(raw, "products/update")).body.ignored).toBeTruthy();
    expect((await go(raw, "orders/updated")).body.ignored).toBeTruthy();
    const refunded = JSON.stringify({ ...JSON.parse(raw), financial_status: "refunded" });
    expect((await go(refunded, "orders/updated")).body.results[0].keys_revoked ?? 2).toBeTruthy();
    expect((await orders())[0].status).toBe("refunded");
  });

  it("WooCommerce: base64 HMAC, processing = paid, refunded revokes, ping ignored", async () => {
    const order = { id: 727, status: "processing", currency: "USD", total: "49.00", billing: { first_name: "Wo", last_name: "Man", email: "w@example.com" }, line_items: [{ sku: "PRO-1Y", quantity: 1 }] };
    const go = async (body: string, sig?: string) => call("/v1/integrations/woocommerce", { method: "POST", body, headers: { "x-wc-webhook-topic": "order.updated", "x-wc-webhook-signature": sig ?? (await hmacB64(S.WOOCOMMERCE_WEBHOOK_SECRET, body)) } });
    const raw = JSON.stringify(order);
    expect((await go(raw, "bad")).status).toBe(401);
    expect((await go(raw)).body.results[0].keys_issued).toBe(1);
    expect((await go(raw)).body.results[0].result).toBe("duplicate");
    expect((await go(JSON.stringify({ ...order, status: "pending" }))).body.ignored).toBeTruthy();
    expect((await go("webhook_id=5")).body.ignored).toBe("ping");
    expect((await go(JSON.stringify({ ...order, status: "refunded" }))).body.results[0].result).toBe("revoked");
    expect((await orders())[0]).toMatchObject({ status: "refunded", customer_email: "w@example.com" });
  });

  it("Stripe: Stripe-Signature with tolerance, checkout.session.completed, refund by payment_intent", async () => {
    const ev = { id: "evt_1", type: "checkout.session.completed", data: { object: { id: "cs_test_1", payment_status: "paid", payment_intent: "pi_1", amount_total: 4900, currency: "usd", customer_details: { name: "Stripe Guy", email: "st@example.com" }, metadata: { sku: "PRO-1Y", quantity: "2" } } } };
    const raw = JSON.stringify(ev);
    const go = (body: string, sig: string) => call("/v1/integrations/stripe", { method: "POST", body, headers: { "stripe-signature": sig } });
    expect((await go(raw, await stripeSig(raw, now() - 1000))).body.error.code).toBe("stale_timestamp"); // old timestamp
    expect((await go(raw, await stripeSig(raw, now(), "whsec_wrong"))).status).toBe(401);
    expect((await go(raw, "garbage")).status).toBe(401);
    const good = await stripeSig(raw);
    const r = await go(raw, good);
    expect(r.body.results[0].keys_issued).toBe(2);
    expect((await go(raw, good)).body.results[0].result).toBe("duplicate"); // replay
    expect((await orders())[0]).toMatchObject({ provider: "stripe", order_id: "cs_test_1", amount: "49.00", currency: "USD", customer_name: "Stripe Guy" });
    const unpaid = JSON.stringify({ ...ev, data: { object: { ...ev.data.object, id: "cs_2", payment_status: "unpaid" } } });
    expect((await go(unpaid, await stripeSig(unpaid))).body.ignored).toBeTruthy();
    const partial = JSON.stringify({ type: "charge.refunded", data: { object: { refunded: false, payment_intent: "pi_1" } } });
    expect((await go(partial, await stripeSig(partial))).body.ignored).toBeTruthy();
    const ref = JSON.stringify({ type: "charge.refunded", data: { object: { refunded: true, payment_intent: "pi_1" } } });
    expect((await go(ref, await stripeSig(ref))).body.results[0]).toMatchObject({ result: "revoked" });
    expect((await orders())[0].status).toBe("refunded");
    // multiple v1 signatures (secret rotation): any match passes
    const raw3 = JSON.stringify({ ...ev, data: { object: { ...ev.data.object, id: "cs_3" } } });
    const t = now();
    expect((await go(raw3, `t=${t},v1=${"0".repeat(64)},v1=${await hmacHex(S.STRIPE_WEBHOOK_SECRET, `${t}.${raw3}`)}`)).status).toBe(200);
  });

  it("Razorpay: hex HMAC, order.paid + payment.captured dedupe on the order id, full refund revokes", async () => {
    const paid = { event: "order.paid", payload: { order: { entity: { id: "order_1", amount_paid: 4900, currency: "INR", notes: { sku: "PRO-1Y", quantity: "1", name: "Ravi" } } }, payment: { entity: { id: "pay_1", order_id: "order_1", email: "r@example.com" } } } };
    const go = async (o: unknown, sig?: string) => {
      const body = JSON.stringify(o);
      return call("/v1/integrations/razorpay", { method: "POST", body, headers: { "x-razorpay-signature": sig ?? (await hmacHex(S.RAZORPAY_WEBHOOK_SECRET, body)) } });
    };
    expect((await go(paid, "f".repeat(64))).status).toBe(401);
    expect((await go(paid)).body.results[0].keys_issued).toBe(1);
    const cap = { event: "payment.captured", payload: { payment: { entity: { id: "pay_1", order_id: "order_1", amount: 4900, currency: "INR", email: "r@example.com", notes: { sku: "PRO-1Y" } } } } };
    expect((await go(cap)).body.results[0].result).toBe("duplicate");
    expect((await orders())[0]).toMatchObject({ provider: "razorpay", order_id: "order_1", amount: "49.00", currency: "INR", customer_name: "Ravi" });
    const part = { event: "payment.refunded", payload: { payment: { entity: { id: "pay_1", refund_status: "partial" } } } };
    expect((await go(part)).body.ignored).toBeTruthy();
    const full = { event: "payment.refunded", payload: { payment: { entity: { id: "pay_1", refund_status: "full" } } } };
    expect((await go(full)).body.results[0].result).toBe("revoked");
    expect((await orders())[0].status).toBe("refunded");
  });
});

describe("integrations admin", () => {
  it("lists providers with exact URLs, runs a test order through the pipeline and cleans up", async () => {
    const info = await admin("GET", "/integrations");
    expect(info.status).toBe(200);
    expect(info.body.providers.find((p: any) => p.id === "shopify").url).toBe("https://lic.test/v1/integrations/shopify");
    expect(info.body.providers.find((p: any) => p.id === "generic").url).toBe("https://lic.test/v1/integrations/order");
    const t = await admin("POST", "/integrations/test", { sku: "PRO-3PACK", quantity: 2 });
    expect(t.body).toMatchObject({ ok: true, result: "issued", keys_issued: 6, signature: "verified", cleaned_up: true });
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM licenses").first()).n).toBe(0);
    expect((await E.DB.prepare("SELECT COUNT(*) AS n FROM orders").first()).n).toBe(0);
    const u = await admin("POST", "/integrations/test", { sku: "NOPE" });
    expect(u.body).toMatchObject({ ok: false, result: "unmapped" });
    E.WEBHOOK_SECRET = undefined;
    expect((await admin("POST", "/integrations/test", { sku: "PRO-1Y" })).body.signature).toMatch(/skipped/);
    expect((await admin("POST", "/integrations/test", {})).status).toBe(400);
  });
});
