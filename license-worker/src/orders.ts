import { parseStored, summarize } from "./entitlements";
import { providerConfigured, sendViaResend, termText } from "./email";
import type { Rendered } from "./email";
import { generateKey, hashKey } from "./keys";
import { closeLicenseSocket } from "./live";
import type { Env } from "./types";
import { b64decode, b64encode, log, newId, nowSec, utf8 } from "./util";

export const MAX_KEYS_PER_ORDER = 500;

export interface OrderItem {
  sku: string;
  quantity: number;
}
export interface OrderEvent {
  provider: string;
  order_id: string | null; // null: match by external_ref (refund events that only carry a payment reference)
  kind: "paid" | "refunded" | "cancelled";
  customer_name: string | null;
  customer_email: string | null;
  items: OrderItem[];
  amount: string | null;
  currency: string | null;
  external_ref: string | null;
  raw_sha256: string;
  test?: boolean;
}
export interface OrderResult {
  result: "issued" | "duplicate" | "unmapped" | "revoked" | "ignored";
  order?: string; // internal order id
  keys_issued: number;
  keys_revoked?: number;
  email?: "sent" | "no_provider" | "no_recipient" | "failed" | "test" | null;
}

// ----------------------------------------------------------- pending e-mail (keys) encryption

async function pendingKey(env: Env): Promise<CryptoKey> {
  const raw = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8("orders-pending-v1:" + env.KEY_HMAC_SECRET)));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}
export async function sealPending(env: Env, data: unknown): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await pendingKey(env), utf8(JSON.stringify(data))));
  const out = new Uint8Array(12 + ct.length);
  out.set(iv);
  out.set(ct, 12);
  return b64encode(out);
}
export async function openPending<T = any>(env: Env, sealed: string | null): Promise<T | null> {
  if (!sealed) return null;
  try {
    const b = b64decode(sealed);
    const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b.slice(0, 12) }, await pendingKey(env), b.slice(12));
    return JSON.parse(new TextDecoder().decode(pt));
  } catch {
    return null;
  }
}

// ----------------------------------------------------------- keys for a plan

export interface PlanRow {
  id: string;
  name: string;
  description: string | null;
  price_display: string | null;
  term_seconds: number | null;
  entitlements_json: string;
  active: number;
  created_at: number;
}

export interface IssueOpts {
  plan: PlanRow;
  count: number;
  customer_name: string | null;
  customer_email: string | null;
  note: string | null;
  batch_id: string;
  now: number;
}
/** Insert `count` unused keys carrying the plan's term + entitlements. Returns raw keys (shown once, never stored). */
export async function issueKeys(env: Env, o: IssueOpts): Promise<{ id: string; key: string }[]> {
  const term = o.plan.term_seconds;
  const planCol = term === null ? "lifetime" : "custom";
  const transfers = term !== null && term <= 30 * 86400 ? 0 : 1;
  const rows: { id: string; key: string; hash: string }[] = [];
  for (let i = 0; i < o.count; i++) {
    const key = await generateKey();
    rows.push({ id: newId("lic"), key, hash: await hashKey(key, env.KEY_HMAC_SECRET) });
  }
  const ins = rows.map((r) =>
    env.DB.prepare(
      `INSERT INTO licenses (id, key_hash, key_hint, plan, status, redeem_by, created_at, customer_name, customer_email, notes, batch_id, transfers_remaining, term_seconds, entitlements_json, plan_id)
       VALUES (?1,?2,?3,?4,'unused',NULL,?5,?6,?7,?8,?9,?10,?11,?12,?13)`,
    ).bind(r.id, r.hash, r.key.slice(-4), planCol, o.now, o.customer_name, o.customer_email, o.note, o.batch_id, transfers, term, o.plan.entitlements_json, o.plan.id),
  );
  for (let i = 0; i < ins.length; i += 50) await env.DB.batch(ins.slice(i, i + 50));
  return rows.map((r) => ({ id: r.id, key: r.key }));
}

// ----------------------------------------------------------- e-mail

export interface KeyGroup {
  plan_name: string;
  term_seconds: number | null;
  entitlements_json: string;
  keys: string[];
}

export function renderOrderEmail(env: Env, o: { customer_name: string | null; groups: KeyGroup[] }): Rendered {
  const product = env.PRODUCT_NAME || "LeadOutreach";
  const publisher = env.PUBLISHER_NAME || "Arth";
  const name = o.customer_name ? o.customer_name.replace(/[\r\n]/g, " ").slice(0, 80) : "";
  const many = o.groups.reduce((n, g) => n + g.keys.length, 0) > 1;
  const lines: string[] = [name ? `Hi ${name},` : "Hi,", "", `Thank you for your purchase. Your ${product} license key${many ? "s are" : " is"} below.`];
  for (const g of o.groups) {
    const validity = g.term_seconds === null ? "lifetime (it never expires)" : termText("custom", g.term_seconds);
    lines.push("", `Plan: ${g.plan_name}`, `Valid for: ${validity}, counted from the first activation`);
    for (const k of g.keys) lines.push("", `    ${k}`);
    lines.push("", "What is included:");
    for (const l of summarize(parseStored(g.entitlements_json))) lines.push(`  - ${l}`);
  }
  lines.push(
    "",
    "How to activate:",
    `  1. Install ${product}${env.DOWNLOAD_URL ? " from the download link below" : ""} and open it.`,
    "  2. On the license screen, paste the key and click Activate.",
    "  3. Each key binds to one computer (an internet connection is needed once).",
    "",
    "Please keep your key private.",
  );
  if (env.DOWNLOAD_URL) lines.push("", `Download: ${env.DOWNLOAD_URL}`);
  if (env.SUPPORT_EMAIL) lines.push("", `Need help, or want to move a license to a new computer? Contact ${env.SUPPORT_EMAIL}.`);
  lines.push("", "Best regards,", publisher);
  return { subject: `Your ${product} license key${many ? "s" : ""}`, body: lines.join("\n") };
}

type EmailState = "sent" | "no_provider" | "no_recipient" | "failed" | "test";

/** Send (or park) the order e-mail. On success the sealed copy is dropped; otherwise it is kept so the dashboard can copy/resend. */
export async function deliverOrderEmail(
  env: Env,
  orderRowId: string,
  to: string | null,
  rendered: Rendered,
  licenseIds: string[],
  isTest: boolean,
  now: number,
  fetchImpl: typeof fetch = fetch,
): Promise<EmailState> {
  let state: EmailState;
  let error: string | null = null;
  if (isTest) {
    state = "test";
    error = "test_order";
  } else if (!providerConfigured(env)) {
    state = "no_provider";
    error = "no_provider";
  } else if (!to) {
    state = "no_recipient";
    error = "no_recipient";
  } else {
    const r = await sendViaResend(env, to, rendered, fetchImpl);
    if (r.ok) state = "sent";
    else {
      state = "failed";
      error = r.error ?? "send_failed";
    }
  }
  if (state === "sent") {
    await env.DB.prepare("UPDATE orders SET emailed_at = ?2, email_error = NULL, pending_json = NULL WHERE id = ?1").bind(orderRowId, now).run();
    for (let i = 0; i < licenseIds.length; i += 50) {
      const part = licenseIds.slice(i, i + 50);
      await env.DB.prepare(`UPDATE licenses SET emailed_at = ?, emailed_to = ? WHERE id IN (${part.map(() => "?").join(",")})`).bind(now, to, ...part).run();
    }
  } else {
    await env.DB.prepare("UPDATE orders SET email_error = ?2, pending_json = ?3 WHERE id = ?1")
      .bind(orderRowId, error, await sealPending(env, { to, subject: rendered.subject, body: rendered.body })).run();
  }
  if (!isTest) await env.DB.prepare("INSERT INTO email_log (ts, license_id, to_email, mode, status, error, subject) VALUES (?1,NULL,?2,?3,?4,?5,?6)")
    .bind(now, to, state === "sent" || state === "failed" ? "resend" : "template", state === "sent" ? "sent" : state === "failed" ? "failed" : "prepared", state === "failed" ? error : null, rendered.subject)
    .run();
  return state;
}

// ----------------------------------------------------------- pipeline

async function auditHook(env: Env, provider: string, action: string, target: string | null, detail: unknown) {
  await env.DB.prepare("INSERT INTO admin_audit (ts, actor, action, target, detail_json, ip_hash) VALUES (?1,?2,?3,?4,?5,NULL)")
    .bind(nowSec(), `webhook:${provider}`.slice(0, 40), action, target, JSON.stringify(detail))
    .run();
}

const chunks = <T>(a: T[], n: number): T[][] => {
  const out: T[][] = [];
  for (let i = 0; i < a.length; i += n) out.push(a.slice(i, i + n));
  return out;
};

export async function revokeLicenses(env: Env, ids: string[]): Promise<number> {
  let n = 0;
  for (const part of chunks(ids, 50)) {
    const r = await env.DB.prepare(`UPDATE licenses SET status = 'revoked' WHERE status != 'revoked' AND id IN (${part.map(() => "?").join(",")})`).bind(...part).run();
    n += r.meta.changes ?? 0;
  }
  await Promise.all(ids.map((id) => closeLicenseSocket(env, id, "revoked").catch(() => {})));
  return n;
}

export async function processOrder(env: Env, ev: OrderEvent, fetchImpl: typeof fetch = fetch): Promise<OrderResult> {
  const now = nowSec();
  if (ev.kind === "paid") return processPaid(env, ev, now, fetchImpl);
  return processReversal(env, ev, now);
}

async function processReversal(env: Env, ev: OrderEvent, now: number): Promise<OrderResult> {
  const row = ev.order_id
    ? await env.DB.prepare("SELECT * FROM orders WHERE provider = ?1 AND order_id = ?2").bind(ev.provider, ev.order_id).first<any>()
    : ev.external_ref
      ? await env.DB.prepare("SELECT * FROM orders WHERE provider = ?1 AND external_ref = ?2 ORDER BY created_at DESC LIMIT 1").bind(ev.provider, ev.external_ref).first<any>()
      : null;
  if (!row) return { result: "ignored", keys_issued: 0 };
  if (row.status === "refunded" || row.status === "cancelled") return { result: "duplicate", order: row.id, keys_issued: 0 };
  const ids: string[] = row.license_ids_json ? JSON.parse(row.license_ids_json) : [];
  const auto = (env.AUTO_REVOKE_ON_REFUND ?? "true").toLowerCase() !== "false" && env.AUTO_REVOKE_ON_REFUND !== "0";
  let revoked = 0;
  if (auto && ids.length) revoked = await revokeLicenses(env, ids);
  await env.DB.prepare("UPDATE orders SET status = ?2, pending_json = NULL, note = ?3 WHERE id = ?1")
    .bind(row.id, ev.kind, auto ? `${ev.kind}: ${revoked} key(s) revoked` : `${ev.kind}: auto-revoke is off, keys left active`)
    .run();
  await auditHook(env, ev.provider, "order_" + ev.kind, row.id, { keys_revoked: revoked, auto_revoke: auto });
  log("info", "order reversal", { provider: ev.provider, kind: ev.kind, revoked });
  return { result: "revoked", order: row.id, keys_issued: 0, keys_revoked: revoked };
}

async function processPaid(env: Env, ev: OrderEvent, now: number, fetchImpl: typeof fetch): Promise<OrderResult> {
  if (!ev.order_id) return { result: "ignored", keys_issued: 0 };
  // map SKUs -> plans
  const wanted = new Map<string, number>();
  for (const it of ev.items) {
    const sku = (it.sku ?? "").trim();
    wanted.set(sku, (wanted.get(sku) ?? 0) + Math.max(1, Math.min(1000, Math.floor(it.quantity) || 1)));
  }
  const mapped: { sku: string; qty: number; qpu: number; plan: PlanRow }[] = [];
  const unmapped: string[] = [];
  for (const [sku, qty] of wanted) {
    const m = sku
      ? await env.DB.prepare(
          `SELECT s.sku, s.quantity_per_unit, p.id, p.name, p.description, p.price_display, p.term_seconds, p.entitlements_json, p.active, p.created_at
           FROM skus s JOIN plans p ON p.id = s.plan_id WHERE s.sku = ?1`,
        ).bind(sku).first<any>()
      : null;
    if (!m) unmapped.push(sku || "(no sku)");
    else mapped.push({ sku: m.sku, qty, qpu: m.quantity_per_unit, plan: { id: m.id, name: m.name, description: m.description, price_display: m.price_display, term_seconds: m.term_seconds, entitlements_json: m.entitlements_json, active: m.active, created_at: m.created_at } });
  }
  const total = mapped.reduce((n, m) => n + m.qty * m.qpu, 0);
  const tooMany = total > MAX_KEYS_PER_ORDER;
  const status = tooMany ? "failed" : mapped.length ? "paid" : "unmapped";
  const note = tooMany ? `too many keys (${total})` : unmapped.length ? `unmapped SKU: ${unmapped.join(", ")}` : null;
  const rowId = newId("ord");

  const ins = await env.DB.prepare(
    `INSERT INTO orders (id, provider, order_id, status, customer_name, customer_email, sku, quantity, amount, currency, raw_sha256, created_at, is_test, external_ref, items_json, note)
     VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16)
     ON CONFLICT(provider, order_id) DO NOTHING`,
  )
    .bind(rowId, ev.provider, ev.order_id, status, ev.customer_name, ev.customer_email, [...wanted.keys()].join(", ") || null, [...wanted.values()].reduce((a, b) => a + b, 0), ev.amount, ev.currency, ev.raw_sha256, now, ev.test ? 1 : 0, ev.external_ref, JSON.stringify(ev.items.slice(0, 50)), note)
    .run();
  let orderRowId = rowId;
  if (ins.meta.changes !== 1) {
    // a retry: only a previously FAILED order with no keys may be reprocessed (claimed atomically)
    const ex = await env.DB.prepare("SELECT id, status, license_ids_json FROM orders WHERE provider = ?1 AND order_id = ?2").bind(ev.provider, ev.order_id).first<any>();
    if (!ex) return { result: "duplicate", keys_issued: 0 };
    const claim = ex.status === "failed" && !ex.license_ids_json
      ? await env.DB.prepare("UPDATE orders SET status = ?2, note = ?3 WHERE id = ?1 AND status = 'failed' AND license_ids_json IS NULL").bind(ex.id, status, note).run()
      : null;
    if (!claim || claim.meta.changes !== 1) return { result: "duplicate", order: ex.id, keys_issued: 0 };
    orderRowId = ex.id;
  }
  if (status !== "paid") {
    await auditHook(env, ev.provider, "order_" + status, orderRowId, { note });
    return { result: status === "unmapped" ? "unmapped" : "ignored", order: orderRowId, keys_issued: 0 };
  }

  try {
    const groups: KeyGroup[] = [];
    const ids: string[] = [];
    const batch = "ord_" + orderRowId.slice(4);
    for (const m of mapped) {
      const keys = await issueKeys(env, {
        plan: m.plan,
        count: m.qty * m.qpu,
        customer_name: ev.customer_name,
        customer_email: ev.customer_email,
        note: `Order ${ev.provider}:${ev.order_id}`.slice(0, 200),
        batch_id: batch,
        now,
      });
      ids.push(...keys.map((k) => k.id));
      groups.push({ plan_name: m.plan.name, term_seconds: m.plan.term_seconds, entitlements_json: m.plan.entitlements_json, keys: keys.map((k) => k.key) });
    }
    await env.DB.prepare("UPDATE orders SET license_ids_json = ?2 WHERE id = ?1").bind(orderRowId, JSON.stringify(ids)).run();
    const rendered = renderOrderEmail(env, { customer_name: ev.customer_name, groups });
    const email = await deliverOrderEmail(env, orderRowId, ev.customer_email, rendered, ids, !!ev.test, now, fetchImpl);
    await auditHook(env, ev.provider, "order_paid", orderRowId, { keys: ids.length, email, unmapped });
    log("info", "order issued", { provider: ev.provider, keys: ids.length, email });
    return { result: "issued", order: orderRowId, keys_issued: ids.length, email };
  } catch (e) {
    await env.DB.prepare("UPDATE orders SET status = 'failed', note = ?2 WHERE id = ?1 AND license_ids_json IS NULL")
      .bind(orderRowId, "processing error: " + String((e as Error)?.message ?? e).slice(0, 150)).run();
    throw e;
  }
}

