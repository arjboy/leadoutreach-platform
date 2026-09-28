import { HttpError, bad, body, audit, extendCore, getLicense, optStr, parseTerm } from "./admin";
import type { AC } from "./admin";
import { providerConfigured, sendViaResend } from "./email";
import { EntError, applyPatch, fullFrom, parseStored, validatePatch } from "./entitlements";
import type { Entitlements } from "./entitlements";
import { PROVIDERS, providerEnabled, secretFor, sha256Hex, hmacHex, verifySignature } from "./integrations";
import { broadcastAll, refreshLicenseSocket } from "./live";
import { openPending, processOrder, revokeLicenses } from "./orders";
import type { PlanRow } from "./orders";
import { hit } from "./ratelimit";
import type { LicenseRow } from "./types";
import { json, newId, randomHex } from "./util";

const PLAN_ID_RE = /^plan_[0-9a-z]{2,16}$/;
const LIC_ID_RE = /^lic_[0-9a-f]{12}$/;
const ORD_ID_RE = /^ord_[0-9a-f]{12}$/;
const BULK_CAP = 500;

const wrapEnt = <T>(f: () => T): T => {
  try {
    return f();
  } catch (e) {
    if (e instanceof EntError) throw bad(e.message);
    throw e;
  }
};
export const parsePatch = (v: unknown) => wrapEnt(() => validatePatch(v));

async function rate(c: AC, name: string, limit: number) {
  const wait = await hit(c.env, `${name}:${c.ipHash}`, 60, limit);
  if (wait) throw new HttpError(429, "rate_limited", "Too many requests", { "retry-after": String(wait) });
}

// ------------------------------------------------------------------- plans

function planOut(p: any) {
  return {
    id: p.id,
    name: p.name,
    description: p.description ?? null,
    price_display: p.price_display ?? null,
    term_seconds: p.term_seconds ?? null,
    entitlements: parseStored(p.entitlements_json),
    active: !!p.active,
    created_at: p.created_at,
    licenses: p.licenses ?? 0,
    skus: p.skus ?? 0,
  };
}

export async function loadPlan(c: AC, id: string): Promise<PlanRow> {
  if (!PLAN_ID_RE.test(id)) throw new HttpError(404, "not_found", "Plan not found");
  const p = await c.env.DB.prepare("SELECT * FROM plans WHERE id = ?1").bind(id).first<PlanRow>();
  if (!p) throw new HttpError(404, "not_found", "Plan not found");
  return p;
}

function planTerm(b: Record<string, any>, fallback: number | null | undefined): number | null {
  if (b.lifetime === true || (b.term_seconds === null && "term_seconds" in b)) return null;
  if (b.term_seconds !== undefined || b.term_value !== undefined) return parseTerm(b);
  if (fallback === undefined) throw bad("term_seconds (or term_value + term_unit, or lifetime:true) is required");
  return fallback;
}

async function plans(c: AC, seg: string[]) {
  const m = c.req.method;
  const id = seg[0];
  const sub = seg[1];
  if (!id) {
    if (m === "GET") {
      const all = c.url.searchParams.get("include_archived") === "1";
      const r = await c.env.DB.prepare(
        `SELECT p.*, (SELECT COUNT(*) FROM licenses l WHERE l.plan_id = p.id) AS licenses, (SELECT COUNT(*) FROM skus s WHERE s.plan_id = p.id) AS skus
         FROM plans p ${all ? "" : "WHERE p.active = 1"} ORDER BY p.created_at, p.name`,
      ).all();
      return json({ plans: (r.results as any[]).map(planOut) });
    }
    if (m === "POST") {
      const b = await body(c.req);
      const name = optStr(b.name, 80, "name");
      if (!name) throw bad("name is required");
      const term = planTerm(b, undefined);
      const ent = wrapEnt(() => fullFrom(b.entitlements ?? {}));
      const priceDisplay = optStr(b.price_display, 80, "price_display");
      const pid = newId("plan");
      await c.env.DB.prepare("INSERT INTO plans (id, name, description, price_display, term_seconds, entitlements_json, active, created_at) VALUES (?1,?2,?3,?4,?5,?6,1,?7)")
        .bind(pid, name, optStr(b.description, 300, "description"), priceDisplay, term, JSON.stringify(ent), c.now).run();
      await audit(c, "plan_create", pid, { name, term_seconds: term });
      return json({ id: pid }, 201);
    }
    throw new HttpError(405, "method_not_allowed");
  }
  const p = await loadPlan(c, id);
  if (!sub) {
    if (m === "GET") {
      const cnt = await c.env.DB.prepare("SELECT (SELECT COUNT(*) FROM licenses WHERE plan_id = ?1) AS licenses, (SELECT COUNT(*) FROM skus WHERE plan_id = ?1) AS skus").bind(id).first<any>();
      return json({ plan: planOut({ ...p, ...cnt }) });
    }
    if (m === "PUT" || m === "PATCH") {
      const b = await body(c.req);
      const name = "name" in b ? optStr(b.name, 80, "name") : p.name;
      if (!name) throw bad("name cannot be empty");
      const term = "term_seconds" in b || "term_value" in b || "lifetime" in b ? planTerm(b, p.term_seconds) : p.term_seconds;
      const ent = b.entitlements !== undefined ? wrapEnt(() => fullFrom(b.entitlements)) : parseStored(p.entitlements_json);
      const active = "active" in b ? (b.active === false ? 0 : 1) : p.active;
      const priceDisplay = "price_display" in b ? optStr(b.price_display, 80, "price_display") : p.price_display;
      await c.env.DB.prepare("UPDATE plans SET name=?2, description=?3, term_seconds=?4, entitlements_json=?5, active=?6, price_display=?7 WHERE id=?1")
        .bind(id, name, "description" in b ? optStr(b.description, 300, "description") : p.description, term, JSON.stringify(ent), active, priceDisplay).run();
      await audit(c, "plan_update", id, { name, term_seconds: term, active });
      return json({ ok: true, note: "Existing keys keep their entitlements until you use Apply to keys." });
    }
    if (m === "DELETE") {
      await c.env.DB.prepare("UPDATE plans SET active = 0 WHERE id = ?1").bind(id).run();
      await audit(c, "plan_archive", id);
      return json({ ok: true, archived: true });
    }
    throw new HttpError(405, "method_not_allowed");
  }
  if (sub === "duplicate" && m === "POST") {
    const b = await body(c.req);
    const name = optStr(b.name, 80, "name") ?? `${p.name} (copy)`.slice(0, 80);
    const pid = newId("plan");
    await c.env.DB.prepare("INSERT INTO plans (id, name, description, price_display, term_seconds, entitlements_json, active, created_at) VALUES (?1,?2,?3,?4,?5,?6,1,?7)")
      .bind(pid, name, p.description, p.price_display, p.term_seconds, p.entitlements_json, c.now).run();
    await audit(c, "plan_duplicate", pid, { from: id });
    return json({ id: pid }, 201);
  }
  if (sub === "apply" && m === "POST") {
    const b = await body(c.req);
    const r = await c.env.DB.prepare("SELECT id FROM licenses WHERE plan_id = ?1").bind(id).all<{ id: string }>();
    const ids = (r.results ?? []).map((x) => x.id);
    if (b.dry_run === true) return json({ dry_run: true, would_update: ids.length });
    if (b.confirm !== true) throw bad("confirm:true is required");
    await rate(c, "adminentbulk", 10);
    for (let i = 0; i < ids.length; i += 50) {
      const part = ids.slice(i, i + 50);
      await c.env.DB.prepare(`UPDATE licenses SET entitlements_json = ? WHERE id IN (${part.map(() => "?").join(",")})`).bind(p.entitlements_json, ...part).run();
    }
    await audit(c, "plan_apply", id, { licenses: ids.length });
    await pushRefresh(c, ids);
    return json({ updated: ids.length });
  }
  throw new HttpError(404, "not_found", "No such endpoint");
}

async function pushRefresh(c: AC, ids: string[]) {
  try {
    if (ids.length <= 100) await Promise.all(ids.map((i) => refreshLicenseSocket(c.env, i)));
    else await broadcastAll(c.env, { type: "refresh" });
  } catch {}
}

// ------------------------------------------------------- entitlement edits

function changedKeys(a: Entitlements, b: Entitlements): string[] {
  const out: string[] = [];
  for (const sect of ["limits", "features", "policy"] as const) {
    for (const k of Object.keys((b as any)[sect])) if ((a as any)[sect][k] !== (b as any)[sect][k]) out.push(`${sect}.${k}`);
  }
  return out;
}

function nextEnt(lic: Pick<LicenseRow, "entitlements_json">, patchIn: unknown, mode: unknown): Entitlements {
  if (mode !== undefined && mode !== "merge" && mode !== "replace") throw bad("mode must be merge or replace");
  const patch = parsePatch(patchIn);
  return mode === "replace" ? applyPatch(fullFrom({}), patch) : applyPatch(parseStored(lic.entitlements_json), patch);
}

/** PATCH /licenses/:id/entitlements */
export async function patchEntitlements(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  await rate(c, "adminent", 60);
  const b = await body(c.req);
  if (b.entitlements === undefined) throw bad("entitlements is required");
  const next = nextEnt(l, b.entitlements, b.mode);
  let extended: unknown = null;
  if (b.also_extend_term !== undefined && b.also_extend_term !== null && b.also_extend_term !== false) {
    const days = Number(b.also_extend_term);
    if (!Number.isInteger(days)) throw bad("also_extend_term must be a number of days");
    extended = await extendCore(c, l, days);
  }
  await c.env.DB.prepare("UPDATE licenses SET entitlements_json = ?2 WHERE id = ?1").bind(id, JSON.stringify(next)).run();
  await audit(c, "set_entitlements", id, { changed: changedKeys(parseStored(l.entitlements_json), next), extended_days: extended ? Number(b.also_extend_term) : 0 });
  const pushed = await refreshLicenseSocket(c.env, id);
  return json({ ok: true, entitlements: next, pushed, extended, note: "Applies at the app's next check, or immediately if the app is open." });
}

/** POST /licenses/bulk-entitlements */
export async function bulkEntitlements(c: AC) {
  const b = await body(c.req);
  const dry = b.dry_run === true;
  const patch = b.entitlements === undefined ? (() => { throw bad("entitlements is required"); })() : b.entitlements;
  let ids: string[];
  if (Array.isArray(b.ids)) {
    if (b.filter !== undefined) throw bad("Send ids or filter, not both");
    if (b.ids.length > BULK_CAP) throw bad(`At most ${BULK_CAP} licenses per request`);
    for (const i of b.ids) if (typeof i !== "string" || !LIC_ID_RE.test(i)) throw bad("ids must be license ids");
    ids = [...new Set<string>(b.ids)];
  } else if (b.filter && typeof b.filter === "object" && !Array.isArray(b.filter)) {
    const f = b.filter;
    const where: string[] = [];
    const args: unknown[] = [];
    if (f.plan_id !== undefined) {
      if (typeof f.plan_id !== "string" || !PLAN_ID_RE.test(f.plan_id)) throw bad("filter.plan_id is not valid");
      where.push("plan_id = ?");
      args.push(f.plan_id);
    }
    if (f.status !== undefined) {
      if (!["unused", "active", "revoked", "expired"].includes(f.status)) throw bad("bad filter.status");
      where.push("status = ?");
      args.push(f.status);
    }
    if (f.plan !== undefined) {
      if (!["week", "year", "lifetime", "custom"].includes(f.plan)) throw bad("bad filter.plan");
      where.push("plan = ?");
      args.push(f.plan);
    }
    if (!where.length) throw bad("filter needs plan_id, status or plan");
    const r = await c.env.DB.prepare(`SELECT id FROM licenses WHERE ${where.join(" AND ")} LIMIT ${BULK_CAP + 1}`).bind(...args).all<{ id: string }>();
    ids = (r.results ?? []).map((x) => x.id);
    if (ids.length > BULK_CAP) throw bad(`More than ${BULK_CAP} licenses match; narrow the filter`);
  } else throw bad("Send ids or filter");
  nextEnt({ entitlements_json: null }, patch, b.mode); // validate before anything else
  if (dry) return json({ dry_run: true, would_update: ids.length });
  if (b.confirm !== true) throw bad("confirm:true is required");
  await rate(c, "adminentbulk", 10);
  let updated = 0;
  for (let i = 0; i < ids.length; i += 50) {
    const part = ids.slice(i, i + 50);
    const rows = (await c.env.DB.prepare(`SELECT id, entitlements_json FROM licenses WHERE id IN (${part.map(() => "?").join(",")})`).bind(...part).all<any>()).results ?? [];
    await c.env.DB.batch(rows.map((r: any) => c.env.DB.prepare("UPDATE licenses SET entitlements_json = ?2 WHERE id = ?1").bind(r.id, JSON.stringify(nextEnt(r, patch, b.mode)))));
    updated += rows.length;
  }
  await audit(c, "bulk_entitlements", null, { updated, mode: b.mode ?? "merge", patch });
  await pushRefresh(c, ids);
  return json({ updated });
}

// -------------------------------------------------------------------- skus

async function skus(c: AC, seg: string[]) {
  const m = c.req.method;
  if (!seg[0]) {
    if (m === "GET") {
      const r = await c.env.DB.prepare("SELECT s.sku, s.plan_id, s.quantity_per_unit, s.note, p.name AS plan_name, p.active AS plan_active FROM skus s LEFT JOIN plans p ON p.id = s.plan_id ORDER BY s.sku").all();
      return json({ skus: r.results });
    }
    if (m === "PUT" || m === "POST") {
      const b = await body(c.req);
      const sku = optStr(b.sku, 100, "sku");
      if (!sku) throw bad("sku is required");
      const plan = await loadPlan(c, String(b.plan_id ?? ""));
      const qpu = b.quantity_per_unit === undefined ? 1 : b.quantity_per_unit;
      if (!Number.isInteger(qpu) || qpu < 1 || qpu > 1000) throw bad("quantity_per_unit must be an integer 1-1000");
      await c.env.DB.prepare("INSERT INTO skus (sku, plan_id, quantity_per_unit, note) VALUES (?1,?2,?3,?4) ON CONFLICT(sku) DO UPDATE SET plan_id = excluded.plan_id, quantity_per_unit = excluded.quantity_per_unit, note = excluded.note")
        .bind(sku, plan.id, qpu, optStr(b.note, 200, "note")).run();
      await audit(c, "sku_set", sku, { plan_id: plan.id, quantity_per_unit: qpu });
      return json({ ok: true }, 201);
    }
    throw new HttpError(405, "method_not_allowed");
  }
  if (m === "DELETE") {
    const sku = decodeURIComponent(seg[0]);
    const r = await c.env.DB.prepare("DELETE FROM skus WHERE sku = ?1").bind(sku).run();
    if (!r.meta.changes) throw new HttpError(404, "not_found", "SKU not found");
    await audit(c, "sku_delete", sku);
    return json({ ok: true });
  }
  throw new HttpError(405, "method_not_allowed");
}

// ------------------------------------------------------------------ orders

function orderOut(o: any) {
  const { pending_json, license_ids_json, items_json, ...rest } = o;
  let ids: string[] = [];
  try {
    ids = license_ids_json ? JSON.parse(license_ids_json) : [];
  } catch {}
  return { ...rest, is_test: !!o.is_test, has_pending: !!pending_json, license_ids: ids, keys_issued: ids.length };
}

async function loadOrder(c: AC, id: string) {
  if (!ORD_ID_RE.test(id)) throw new HttpError(404, "not_found", "Order not found");
  const o = await c.env.DB.prepare("SELECT * FROM orders WHERE id = ?1").bind(id).first<any>();
  if (!o) throw new HttpError(404, "not_found", "Order not found");
  return o;
}

async function markSent(c: AC, o: any) {
  await c.env.DB.prepare("UPDATE orders SET emailed_at = ?2, email_error = NULL, pending_json = NULL WHERE id = ?1").bind(o.id, c.now).run();
  const ids: string[] = o.license_ids_json ? JSON.parse(o.license_ids_json) : [];
  for (let i = 0; i < ids.length; i += 50) {
    const part = ids.slice(i, i + 50);
    await c.env.DB.prepare(`UPDATE licenses SET emailed_at = ? WHERE id IN (${part.map(() => "?").join(",")})`).bind(c.now, ...part).run();
  }
}

async function orders(c: AC, seg: string[]) {
  const m = c.req.method;
  if (!seg[0]) {
    if (m !== "GET") throw new HttpError(405, "method_not_allowed");
    const p = c.url.searchParams;
    const where: string[] = [];
    const args: unknown[] = [];
    const status = p.get("status");
    if (status) {
      if (!["paid", "refunded", "cancelled", "failed", "unmapped"].includes(status)) throw bad("bad status");
      where.push("status = ?");
      args.push(status);
    }
    if (p.get("emailed") === "no") where.push("emailed_at IS NULL AND is_test = 0 AND status = 'paid'");
    const q = (p.get("q") || "").trim().slice(0, 100);
    if (q) {
      where.push("(customer_email LIKE ? ESCAPE '\\' OR customer_name LIKE ? ESCAPE '\\' OR order_id LIKE ? ESCAPE '\\' OR sku LIKE ? ESCAPE '\\')");
      const like = "%" + q.replace(/[\\%_]/g, (x) => "\\" + x) + "%";
      for (let i = 0; i < 4; i++) args.push(like);
    }
    const w = where.length ? "WHERE " + where.join(" AND ") : "";
    const limit = Math.min(200, Math.max(1, parseInt(p.get("limit") || "50", 10) || 50));
    const offset = Math.max(0, parseInt(p.get("offset") || "0", 10) || 0);
    const [rows, cnt] = await c.env.DB.batch([
      c.env.DB.prepare(`SELECT * FROM orders ${w} ORDER BY created_at DESC, id LIMIT ${limit} OFFSET ${offset}`).bind(...args),
      c.env.DB.prepare(`SELECT COUNT(*) AS n FROM orders ${w}`).bind(...args),
    ]);
    return json({ total: (cnt.results as any[])[0].n, orders: (rows.results as any[]).map(orderOut) });
  }
  const o = await loadOrder(c, seg[0]);
  const sub = seg[1];
  if (!sub && m === "GET") {
    const ids: string[] = o.license_ids_json ? JSON.parse(o.license_ids_json) : [];
    const lic = ids.length ? (await c.env.DB.prepare(`SELECT id, key_hint, status, plan_id FROM licenses WHERE id IN (${ids.map(() => "?").join(",")})`).bind(...ids.slice(0, 500)).all()).results : [];
    return json({ order: orderOut(o), licenses: lic });
  }
  if (m !== "POST") throw new HttpError(405, "method_not_allowed");
  if (sub === "reveal") {
    const pend = await openPending(c.env, o.pending_json);
    if (!pend) throw new HttpError(404, "nothing_pending", "The keys for this order are no longer held (already e-mailed or marked as sent).");
    await audit(c, "order_reveal", o.id);
    return json({ email: pend });
  }
  if (sub === "mark-sent") {
    await markSent(c, o);
    await audit(c, "order_mark_sent", o.id);
    return json({ ok: true });
  }
  if (sub === "resend") {
    await rate(c, "adminresend", 20);
    const pend = await openPending(c.env, o.pending_json);
    if (!pend) throw new HttpError(409, "keys_unavailable", "Keys are only held until the order e-mail is sent. Revoke this order's keys and issue new ones from Generate keys.");
    if (!providerConfigured(c.env)) throw new HttpError(409, "no_provider", "E-mail sending is not configured; use Copy email instead.");
    const b = await body(c.req);
    const to = (typeof b.to === "string" && b.to.trim()) || pend.to || o.customer_email;
    if (!to) throw bad("No recipient e-mail address");
    const r = await sendViaResend(c.env, to, { subject: pend.subject, body: pend.body });
    if (!r.ok) {
      await c.env.DB.prepare("UPDATE orders SET email_error = ?2 WHERE id = ?1").bind(o.id, r.error ?? "send_failed").run();
      return json({ ok: false, error: r.error }, 502);
    }
    await markSent(c, o);
    await audit(c, "order_resend", o.id);
    return json({ ok: true });
  }
  if (sub === "revoke") {
    const ids: string[] = o.license_ids_json ? JSON.parse(o.license_ids_json) : [];
    const n = await revokeLicenses(c.env, ids);
    await c.env.DB.prepare("UPDATE orders SET status = 'cancelled', pending_json = NULL, note = ?2 WHERE id = ?1").bind(o.id, `revoked by admin: ${n} key(s)`).run();
    await audit(c, "order_revoke", o.id, { revoked: n });
    return json({ ok: true, revoked: n });
  }
  throw new HttpError(404, "not_found", "No such endpoint");
}

// ------------------------------------------------------------- integrations

async function integrations(c: AC, seg: string[]) {
  const m = c.req.method;
  const base = c.url.origin;
  if (!seg[0] && m === "GET") {
    const headerOf: Record<string, string> = { generic: "X-Signature + X-Timestamp", shopify: "X-Shopify-Hmac-Sha256", woocommerce: "X-WC-Webhook-Signature", stripe: "Stripe-Signature", razorpay: "X-Razorpay-Signature" };
    const eventsOf: Record<string, string> = {
      generic: "paid, refunded, cancelled",
      shopify: "orders/paid, orders/cancelled, orders/updated (refunds)",
      woocommerce: "Order updated (processing/completed = paid, refunded, cancelled)",
      stripe: "checkout.session.completed, charge.refunded",
      razorpay: "order.paid, payment.captured, payment.refunded",
    };
    const secretsSet = PROVIDERS.filter((p) => providerEnabled(c.env, p.id)).length;
    return json({
      providers: PROVIDERS.map((p) => ({ id: p.id, label: p.label, enabled: providerEnabled(c.env, p.id), url: `${base}/v1/integrations/${p.path}`, secret_var: p.secret, signature: headerOf[p.id], events: eventsOf[p.id] })),
      email_mode: providerConfigured(c.env) ? "resend" : "manual",
      auto_revoke_on_refund: (c.env.AUTO_REVOKE_ON_REFUND ?? "true").toLowerCase() !== "false" && c.env.AUTO_REVOKE_ON_REFUND !== "0",
      secrets_set: secretsSet,
    });
  }
  if (seg[0] === "test" && m === "POST") {
    await rate(c, "admintest", 20);
    const b = await body(c.req);
    const sku = optStr(b.sku, 100, "sku");
    if (!sku) throw bad("sku is required");
    const quantity = b.quantity === undefined ? 1 : b.quantity;
    if (!Number.isInteger(quantity) || quantity < 1 || quantity > 50) throw bad("quantity must be 1-50");
    const payload = { order_id: "test-" + randomHex(6), event: "paid", test: true, customer: { name: "Test Customer", email: "test@example.invalid" }, items: [{ sku, quantity }], amount: "0.00", currency: "USD" };
    const raw = JSON.stringify(payload);
    let signature = "skipped: WEBHOOK_SECRET is not set (the endpoint is disabled), pipeline only";
    if (providerEnabled(c.env, "generic")) {
      const ts = String(c.now);
      const h = new Headers({ "x-timestamp": ts, "x-signature": await hmacHex(secretFor(c.env, "generic"), raw) });
      await verifySignature("generic", secretFor(c.env, "generic"), h, raw, c.now);
      signature = "verified";
    }
    const res = await processOrder(c.env, {
      provider: "test", order_id: payload.order_id, kind: "paid", customer_name: "Test Customer", customer_email: "test@example.invalid",
      items: payload.items, amount: "0.00", currency: "USD", external_ref: null, raw_sha256: await sha256Hex(raw), test: true,
    });
    // clean up: the test keys and the order row disappear again
    const row = res.order ? await c.env.DB.prepare("SELECT license_ids_json FROM orders WHERE id = ?1").bind(res.order).first<any>() : null;
    const ids: string[] = row?.license_ids_json ? JSON.parse(row.license_ids_json) : [];
    for (let i = 0; i < ids.length; i += 50) {
      const part = ids.slice(i, i + 50);
      const q = part.map(() => "?").join(",");
      await c.env.DB.batch(["usage_reports", "usage_daily", "activation_log", "email_log", "devices"].map((t) => c.env.DB.prepare(`DELETE FROM ${t} WHERE license_id IN (${q})`).bind(...part)).concat(c.env.DB.prepare(`DELETE FROM licenses WHERE id IN (${q})`).bind(...part)));
    }
    if (res.order) await c.env.DB.prepare("DELETE FROM orders WHERE id = ?1").bind(res.order).run();
    await audit(c, "integration_test", sku, { result: res.result, keys: res.keys_issued });
    return json({ ok: res.result === "issued", result: res.result, keys_issued: res.keys_issued, signature, cleaned_up: true, message: res.result === "issued" ? `Would issue ${res.keys_issued} key(s); test keys removed.` : res.result === "unmapped" ? "That SKU is not mapped to a plan yet." : "Nothing was issued." });
  }
  throw new HttpError(404, "not_found", "No such endpoint");
}

/** Dispatcher for the routes added with entitlements/orders; returns null when the path is not ours. */
export async function routeExt(c: AC, seg: string[]): Promise<Response | null> {
  const [s0, ...rest] = seg;
  if (s0 === "plans") return plans(c, rest);
  if (s0 === "skus") return skus(c, rest);
  if (s0 === "orders") return orders(c, rest);
  if (s0 === "integrations") return integrations(c, rest);
  return null;
}
