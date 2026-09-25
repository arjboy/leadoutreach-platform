import { routeExt, bulkEntitlements, patchEntitlements, parsePatch, loadPlan } from "./admin_ext";
import { applyPatch, parseStored } from "./entitlements";
import { deliverKey, providerConfigured, renderKeyEmail } from "./email";
import { broadcastAll, closeLicenseSocket, liveStats } from "./live";
import { MAX_SEND, fallbackPack, selectRecipients, sendNotice } from "./notice_email";
import { INTERVAL_DEFAULT, INTERVAL_MAX, INTERVAL_MIN, getCheckInterval, setCheckInterval } from "./settings";
import { generateKey, hashKey, normalizeKey, shortHash } from "./keys";
import { hit, peek } from "./ratelimit";
import { deviceList, heavyUsers, materializeExpiry, overview, series } from "./stats";
import type { Env, LicenseRow } from "./types";
import { CUSTOM_MAX_SECONDS, CUSTOM_MIN_SECONDS, VERSION_RE, b64u, ctEqual, json, log, newId, nowSec, readTextCapped, timingSafeEqualStr } from "./util";

const PLANS = ["week", "year", "lifetime", "custom"];
const UNIT_SECONDS: Record<string, number> = { hours: 3600, days: 86400, months: 30 * 86400 };

/** Custom term from `term_seconds`, or `term_value` + `term_unit` (hours|days|months; a month is 30 days). */
export function parseTerm(b: Record<string, any>): number {
  let secs: number;
  if (b.term_seconds !== undefined && b.term_seconds !== null) {
    secs = b.term_seconds;
  } else if (b.term_value !== undefined && b.term_value !== null) {
    const u = UNIT_SECONDS[b.term_unit];
    if (!u) throw bad("term_unit must be hours, days or months");
    if (typeof b.term_value !== "number" || !Number.isFinite(b.term_value) || b.term_value <= 0) throw bad("term_value must be a positive number");
    secs = Math.round(b.term_value * u);
  } else {
    throw bad("A custom plan needs term_seconds (or term_value and term_unit)");
  }
  if (typeof secs !== "number" || !Number.isInteger(secs) || secs < CUSTOM_MIN_SECONDS || secs > CUSTOM_MAX_SECONDS) {
    throw bad("The custom term must be between 1 hour and 10 years");
  }
  return secs;
}
const EMAIL_RE = /^[^\s@<>"]{1,64}@[^\s@<>"]{1,190}\.[^\s@<>"]{2,24}$/;

export class HttpError extends Error {
  constructor(
    public status: number,
    public code: string,
    message?: string,
    public headers: Record<string, string> = {},
  ) {
    super(message ?? code);
  }
}
export const bad = (msg: string) => new HttpError(400, "bad_request", msg);
const num = (v: string | undefined, d: number) => {
  const n = parseInt(v ?? "", 10);
  return Number.isFinite(n) && n > 0 ? n : d;
};

export interface AC {
  env: Env;
  req: Request;
  url: URL;
  now: number;
  ipHash: string;
}

// -------------------------------------------------------------------- helpers

export async function body(req: Request): Promise<Record<string, any>> {
  const text = await readTextCapped(req, 64 * 1024);
  if (text === null) throw bad("Body too large");
  if (!text.trim()) return {};
  try {
    const v = JSON.parse(text);
    if (!v || typeof v !== "object" || Array.isArray(v)) throw 0;
    return v;
  } catch {
    throw bad("Body must be a JSON object");
  }
}

export async function audit(c: AC, action: string, target: string | null, detail: unknown = null) {
  await c.env.DB.prepare(
    "INSERT INTO admin_audit (ts, actor, action, target, detail_json, ip_hash) VALUES (?1,'admin',?2,?3,?4,?5)",
  )
    .bind(c.now, action, target, detail === null ? null : JSON.stringify(detail), c.ipHash)
    .run();
}

export function optStr(v: any, max: number, field: string): string | null {
  if (v === undefined || v === null || v === "") return null;
  if (typeof v !== "string" || v.length > max) throw bad(`${field} must be a string up to ${max} characters`);
  return v.trim() || null;
}
function optEmail(v: any, field = "customer_email"): string | null {
  const s = optStr(v, 254, field);
  if (s && !EMAIL_RE.test(s)) throw bad(`${field} is not a valid e-mail address`);
  return s;
}
function optUrl(v: any, field: string): string | null {
  const s = optStr(v, 500, field);
  if (s && !/^https?:\/\/[^\s]+$/i.test(s)) throw bad(`${field} must be an http(s) URL`);
  return s;
}
function optVersion(v: any, field: string): string | null {
  const s = optStr(v, 32, field);
  if (s && !VERSION_RE.test(s)) throw bad(`${field} must be a dotted version like 1.2.3`);
  return s;
}
function optEpoch(v: any, field: string): number | null {
  if (v === undefined || v === null || v === "") return null;
  if (typeof v !== "number" || !Number.isInteger(v) || v < 0 || v > 4102444800) throw bad(`${field} must be epoch seconds`);
  return v;
}

/** Public fields of a license row; never the key hash or the full machine hash. */
function publicLicense(l: LicenseRow) {
  let usage: unknown = null;
  try {
    usage = l.usage_json ? JSON.parse(l.usage_json) : null;
  } catch {}
  const { key_hash, machine_hash, machine_parts_json, usage_json, entitlements_json, ...rest } = l;
  return {
    ...rest,
    entitlements: parseStored(entitlements_json),
    machine_short: machine_hash ? machine_hash.slice(0, 10) : null,
    usage,
  };
}

export async function getLicense(env: Env, id: string): Promise<LicenseRow> {
  if (!/^lic_[0-9a-f]{12}$/.test(id)) throw new HttpError(404, "not_found", "License not found");
  await materializeExpiry(env, nowSec());
  const l = await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(id).first<LicenseRow>();
  if (!l) throw new HttpError(404, "not_found", "License not found");
  return l;
}

const like = (s: string) => "%" + s.replace(/[\\%_]/g, (m) => "\\" + m) + "%";

// ------------------------------------------------------------------- handlers

async function generate(c: AC) {
  const b = await body(c.req);
  let plan = b.plan;
  let termSecs: number | null;
  let planRow: { id: string; term_seconds: number | null; entitlements_json: string } | null = null;
  if (b.plan_id !== undefined && b.plan_id !== null && b.plan_id !== "") {
    planRow = await loadPlan(c, String(b.plan_id));
    if (!(planRow as any).active) throw bad("That plan is archived");
    const overridden = b.lifetime === true || b.term_seconds !== undefined || b.term_value !== undefined;
    termSecs = overridden ? (b.lifetime === true || b.term_seconds === null ? null : parseTerm(b)) : planRow.term_seconds;
    plan = termSecs === null ? "lifetime" : "custom";
  } else {
    if (!PLANS.includes(plan)) throw bad("plan must be week, year, lifetime or custom (or send plan_id)");
    termSecs = plan === "custom" ? parseTerm(b) : null;
  }
  const entJson = JSON.stringify(
    applyPatch(parseStored(planRow ? planRow.entitlements_json : null), b.entitlements === undefined || b.entitlements === null ? {} : parsePatch(b.entitlements)),
  );
  const recipients: (string | null)[] = [];
  if (Array.isArray(b.emails) && b.emails.length) {
    if (b.emails.length > 200) throw bad("At most 200 recipients per request");
    for (const e of b.emails) recipients.push(optEmail(e, "emails[]"));
  }
  const count = recipients.length ? recipients.length : Number(b.count ?? b.quantity ?? 1);
  if (!Number.isInteger(count) || count < 1 || count > 500) throw bad("count must be 1-500");
  const redeemBy = optEpoch(b.redeem_by, "redeem_by");
  if (redeemBy !== null && redeemBy <= c.now) throw bad("redeem_by must be in the future");
  const customerName = optStr(b.customer_name, 120, "customer_name");
  const customerEmail = optEmail(b.customer_email);
  const note = optStr(b.note, 500, "note");
  const wantEmail = b.email === true;
  const transfers = b.transfers === undefined || b.transfers === null ? (plan === "week" || (termSecs !== null && termSecs <= 30 * 86400) ? 0 : 1) : b.transfers;
  if (!Number.isInteger(transfers) || transfers < 0 || transfers > 100) throw bad("transfers must be an integer 0-100");
  const batchId = newId("batch");

  const rows: { id: string; key: string; hash: string; to: string | null }[] = [];
  for (let i = 0; i < count; i++) {
    const key = await generateKey();
    rows.push({
      id: newId("lic"),
      key,
      hash: await hashKey(key, c.env.KEY_HMAC_SECRET),
      to: recipients.length ? recipients[i] : customerEmail,
    });
  }
  const ins = rows.map((r) =>
    c.env.DB.prepare(
      `INSERT INTO licenses (id, key_hash, key_hint, plan, status, redeem_by, created_at, customer_name, customer_email, notes, batch_id, transfers_remaining, term_seconds, entitlements_json, plan_id)
       VALUES (?1,?2,?3,?4,'unused',?5,?6,?7,?8,?9,?10,?11,?12,?13,?14)`,
    ).bind(r.id, r.hash, r.key.slice(-4), plan, redeemBy, c.now, customerName, r.to, note, batchId, transfers, termSecs, entJson, planRow ? planRow.id : null),
  );
  for (let i = 0; i < ins.length; i += 50) await c.env.DB.batch(ins.slice(i, i + 50));
  await audit(c, "generate_keys", batchId, { count, plan, plan_id: planRow ? planRow.id : null, term_seconds: termSecs, redeem_by: redeemBy, transfers, emailed: wantEmail });

  const keys = [];
  for (const r of rows) {
    const item: Record<string, unknown> = {
      id: r.id,
      key: r.key,
      plan,
      ...(termSecs !== null ? { term_seconds: termSecs } : {}),
      plan_id: planRow ? planRow.id : null,
      redeem_by: redeemBy,
      transfers,
      customer_email: r.to,
    };
    if (wantEmail) {
      item.email = await deliverKey(
        c.env,
        { id: r.id, plan, term_seconds: termSecs, redeem_by: redeemBy, customer_name: customerName, customer_email: r.to },
        r.key,
        r.to,
      );
    }
    keys.push(item);
  }
  return json({ batch_id: batchId, count, keys, email_mode: providerConfigured(c.env) ? "resend" : "template" }, 201);
}

async function planNames(env: Env): Promise<Map<string, string>> {
  const r = await env.DB.prepare("SELECT id, name FROM plans").all<{ id: string; name: string }>();
  return new Map((r.results ?? []).map((p) => [p.id, p.name]));
}

async function listLicenses(c: AC) {
  await materializeExpiry(c.env, c.now);
  const p = c.url.searchParams;
  const where: string[] = [];
  const args: unknown[] = [];
  const status = p.get("status");
  if (status) {
    if (!["unused", "active", "revoked", "expired"].includes(status)) throw bad("bad status");
    where.push("status = ?");
    args.push(status);
  }
  const plan = p.get("plan");
  if (plan) {
    if (!PLANS.includes(plan)) throw bad("bad plan");
    where.push("plan = ?");
    args.push(plan);
  }
  const batch = p.get("batch");
  if (batch) {
    where.push("batch_id = ?");
    args.push(batch.slice(0, 40));
  }
  const q = (p.get("q") || "").trim().slice(0, 100);
  if (q) {
    where.push(
      "(id LIKE ? ESCAPE '\\' OR key_hint LIKE ? ESCAPE '\\' OR customer_name LIKE ? ESCAPE '\\' OR customer_email LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\' OR batch_id LIKE ? ESCAPE '\\')",
    );
    for (let i = 0; i < 6; i++) args.push(like(q));
  }
  const w = where.length ? "WHERE " + where.join(" AND ") : "";
  const limit = Math.min(200, Math.max(1, parseInt(p.get("limit") || "50", 10) || 50));
  const offset = Math.max(0, parseInt(p.get("offset") || "0", 10) || 0);
  const sorts: Record<string, string> = {
    created: "created_at DESC",
    seen: "last_seen_at DESC NULLS LAST",
    expires: "expires_at ASC NULLS LAST",
  };
  const order = sorts[p.get("sort") || "created"] ?? sorts.created;
  const [rows, cnt] = await c.env.DB.batch([
    c.env.DB.prepare(`SELECT * FROM licenses ${w} ORDER BY ${order}, id LIMIT ${limit} OFFSET ${offset}`).bind(...args),
    c.env.DB.prepare(`SELECT COUNT(*) AS n FROM licenses ${w}`).bind(...args),
  ]);
  const names = await planNames(c.env);
  return json({
    total: (cnt.results as any[])[0].n,
    licenses: (rows.results as unknown as LicenseRow[]).map((l) => ({ ...publicLicense(l), plan_name: l.plan_id ? names.get(l.plan_id) ?? null : null })),
  });
}

async function licenseDetail(c: AC, id: string) {
  const lic = await getLicense(c.env, id);
  const since = new Date((c.now - 60 * 86400) * 1000).toISOString().slice(0, 10);
  const [devices, daily, reports, log_, emails] = await c.env.DB.batch([
    c.env.DB.prepare(
      "SELECT id, first_seen, last_seen, country, app_version, os, released_at, substr(machine_hash,1,10) AS machine_short FROM devices WHERE license_id = ?1 ORDER BY id DESC LIMIT 10",
    ).bind(id),
    c.env.DB.prepare(
      "SELECT day, heartbeats, launches, leads_added, messages_sent, messages_failed, leads_total FROM usage_daily WHERE license_id = ?1 AND day >= ?2 ORDER BY day",
    ).bind(id, since),
    c.env.DB.prepare(
      "SELECT ts, launches_since_last, active_days_30, leads_total, leads_added_since_last, messages_sent_since_last, messages_failed_since_last, projects_count, whatsapp_accounts, email_accounts, os, app_version FROM usage_reports WHERE license_id = ?1 ORDER BY ts DESC LIMIT 30",
    ).bind(id),
    c.env.DB.prepare(
      "SELECT ts, event, country, app_version, result, substr(machine_hash,1,10) AS machine_short FROM activation_log WHERE license_id = ?1 ORDER BY id DESC LIMIT 50",
    ).bind(id),
    c.env.DB.prepare("SELECT ts, to_email, mode, status, error FROM email_log WHERE license_id = ?1 ORDER BY id DESC LIMIT 10").bind(id),
  ]);
  const devs = devices.results as any[];
  const pn = lic.plan_id ? (await planNames(c.env)).get(lic.plan_id) ?? null : null;
  return json({
    license: { ...publicLicense(lic), plan_name: pn },
    device: devs.find((d) => d.released_at === null) ?? null,
    devices: devs,
    usage_daily: daily.results,
    usage_reports: reports.results,
    activation_log: log_.results,
    emails: emails.results,
  });
}

async function patchLicense(c: AC, id: string) {
  await getLicense(c.env, id);
  const b = await body(c.req);
  const sets: string[] = [];
  const args: unknown[] = [];
  if ("customer_name" in b) (sets.push("customer_name = ?"), args.push(optStr(b.customer_name, 120, "customer_name")));
  if ("customer_email" in b) (sets.push("customer_email = ?"), args.push(optEmail(b.customer_email)));
  if ("notes" in b) (sets.push("notes = ?"), args.push(optStr(b.notes, 500, "notes")));
  if (!sets.length) throw bad("Nothing to update");
  await c.env.DB.prepare(`UPDATE licenses SET ${sets.join(", ")} WHERE id = ?`).bind(...args, id).run();
  await audit(c, "edit_license", id, { fields: Object.keys(b) });
  return json({ ok: true });
}

async function revoke(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  await c.env.DB.prepare("UPDATE licenses SET status = 'revoked' WHERE id = ?1").bind(id).run();
  await audit(c, "revoke", id, { was: l.status });
  await closeLicenseSocket(c.env, id, "revoked");
  return json({ ok: true, status: "revoked" });
}

async function unrevoke(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  if (l.status !== "revoked") throw new HttpError(409, "conflict", "License is not revoked");
  let status = l.machine_hash ? "active" : "unused";
  if (status === "active" && l.expires_at !== null && l.expires_at <= c.now) status = "expired";
  if (status === "unused" && l.activated_at === null && l.redeem_by !== null && l.redeem_by <= c.now) status = "expired";
  await c.env.DB.prepare("UPDATE licenses SET status = ?2 WHERE id = ?1").bind(id, status).run();
  await audit(c, "unrevoke", id, { now: status });
  return json({ ok: true, status });
}

// ------------------------------------------------------------- license deletion

const DELETE_CAP = 500;
const LIC_ID_RE = /^lic_[0-9a-f]{12}$/;
function chunk<T>(a: T[], n: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < a.length; i += n) out.push(a.slice(i, i + n));
  return out;
}

/**
 * Delete licenses and every dependent row in ONE D1 batch (children first, then licenses).
 * Active licenses (status 'active') are skipped unless include_active is true.
 * Audit: one entry per request, counts + key hints (last 4) + plan/status summary only.
 */
async function deleteLicenses(c: AC, b: Record<string, any>, single: string | null) {
  const dry = b.dry_run === true;
  if (!dry) {
    const wait = await hit(c.env, "admindelete:" + c.ipHash, 60, 30);
    if (wait) throw new HttpError(429, "rate_limited", "Too many delete requests", { "retry-after": String(wait) });
    if (b.confirm !== true) throw bad("confirm:true is required");
  }
  if (b.include_active !== undefined && typeof b.include_active !== "boolean") throw bad("include_active must be true or false");
  const includeActive = b.include_active === true;
  await materializeExpiry(c.env, c.now);

  let ids: string[] = [];
  let mode: string;
  if (single) {
    ids = [single];
    mode = "single";
  } else if (Array.isArray(b.ids)) {
    if (b.filter !== undefined) throw bad("Send ids or filter, not both");
    if (b.ids.length > DELETE_CAP) throw bad(`At most ${DELETE_CAP} licenses per request`);
    for (const i of b.ids) if (typeof i !== "string" || !LIC_ID_RE.test(i)) throw bad("ids must be license ids");
    ids = [...new Set<string>(b.ids)];
    mode = "ids";
  } else if (b.filter && typeof b.filter === "object" && !Array.isArray(b.filter)) {
    const f = b.filter;
    if (!["revoked", "unused", "expired"].includes(f.status)) throw bad("filter.status must be revoked, unused or expired");
    const args: unknown[] = [f.status];
    let extra = "";
    if (f.older_than_days !== undefined && f.older_than_days !== null) {
      if (typeof f.older_than_days !== "number" || !Number.isInteger(f.older_than_days) || f.older_than_days < 0 || f.older_than_days > 36500) throw bad("older_than_days must be a whole number of days");
      extra = " AND created_at < ?";
      args.push(c.now - f.older_than_days * 86400);
    }
    const r = await c.env.DB.prepare(`SELECT id FROM licenses WHERE status = ?${extra} ORDER BY created_at LIMIT ${DELETE_CAP + 1}`).bind(...args).all<{ id: string }>();
    ids = (r.results ?? []).map((x) => x.id);
    if (ids.length > DELETE_CAP) throw bad(`More than ${DELETE_CAP} licenses match; narrow the filter or repeat the request`);
    mode = "filter";
  } else {
    throw bad("Send ids or filter");
  }

  const found: LicenseRow[] = [];
  for (const part of chunk(ids, 50)) {
    const r = await c.env.DB.prepare(`SELECT * FROM licenses WHERE id IN (${part.map(() => "?").join(",")})`).bind(...part).all<LicenseRow>();
    found.push(...(r.results ?? []));
  }
  const notFound = ids.length - found.length;
  const targets = found.filter((l) => includeActive || l.status !== "active");
  const skippedActive = found.length - targets.length;

  if (dry) {
    const by_status: Record<string, number> = {};
    for (const l of found) by_status[l.status] = (by_status[l.status] ?? 0) + 1;
    return json({ dry_run: true, would_delete: targets.length, skipped_active: skippedActive, not_found: notFound, by_status });
  }
  if (targets.length) {
    const stmts: D1PreparedStatement[] = [];
    for (const part of chunk(targets.map((l) => l.id), 50)) {
      const q = part.map(() => "?").join(",");
      for (const t of ["usage_reports", "usage_daily", "activation_log", "email_log", "devices"]) {
        stmts.push(c.env.DB.prepare(`DELETE FROM ${t} WHERE license_id IN (${q})`).bind(...part));
      }
      stmts.push(c.env.DB.prepare(`DELETE FROM licenses WHERE id IN (${q})`).bind(...part));
    }
    await c.env.DB.batch(stmts);
  }

  const summary: Record<string, number> = {};
  for (const l of targets) summary[`${l.plan}/${l.status}`] = (summary[`${l.plan}/${l.status}`] ?? 0) + 1;
  await audit(c, "license_delete", null, {
    mode,
    deleted: targets.length,
    skipped_active: skippedActive,
    not_found: notFound,
    include_active: includeActive,
    key_hints: targets.slice(0, 50).map((l) => l.key_hint),
    summary,
  });
  // best effort: nudge live apps to re-check now (they will get key_not_found)
  await Promise.all(targets.filter((l) => l.machine_hash).map((l) => closeLicenseSocket(c.env, l.id, "deleted").catch(() => {})));
  return json({ deleted: targets.length, skipped_active: skippedActive, not_found: notFound });
}

// ------------------------------------------------------------ device record removal

/**
 * Remove device records (and their usage rows) that belong to REVOKED or EXPIRED licenses only.
 * Never touches the license itself and never anything of an active or unused license.
 * Body: { device_id } or { all_inactive: true }, plus confirm:true (or dry_run:true to just count).
 */
async function removeDevices(c: AC, b: Record<string, any>, single: number | null) {
  const dry = b.dry_run === true;
  if (!dry) {
    const wait = await hit(c.env, "admindelete:" + c.ipHash, 60, 30);
    if (wait) throw new HttpError(429, "rate_limited", "Too many requests", { "retry-after": String(wait) });
    if (b.confirm !== true) throw bad("confirm:true is required");
  }
  if (single === null && b.all_inactive !== true) throw bad("Send all_inactive:true");
  await materializeExpiry(c.env, c.now);
  const base = "FROM devices d JOIN licenses l ON l.id = d.license_id";
  const r =
    single !== null
      ? await c.env.DB.prepare(`SELECT d.id, l.status ${base} WHERE d.id = ?1`).bind(single).all<{ id: number; status: string }>()
      : await c.env.DB.prepare(`SELECT d.id, l.status ${base} WHERE l.status IN ('revoked','expired') LIMIT 5000`).all<{ id: number; status: string }>();
  const rows = r.results ?? [];
  const targets = rows.filter((x) => x.status === "revoked" || x.status === "expired");
  const skippedActive = rows.length - targets.length;
  const notFound = single !== null && rows.length === 0 ? 1 : 0;
  if (dry) return json({ dry_run: true, would_remove: targets.length, skipped_active: skippedActive, not_found: notFound });
  const stmts: D1PreparedStatement[] = [];
  for (const part of chunk(targets.map((x) => x.id), 50)) {
    const q = part.map(() => "?").join(",");
    for (const t of ["usage_reports", "usage_daily", "devices"]) {
      stmts.push(c.env.DB.prepare(`DELETE FROM ${t} WHERE ${t === "devices" ? "id" : "device_id"} IN (${q})`).bind(...part));
    }
  }
  if (stmts.length) await c.env.DB.batch(stmts);
  await audit(c, "device_remove", null, { removed: targets.length, skipped_active: skippedActive, not_found: notFound, mode: single !== null ? "single" : "all_inactive" });
  return json({ removed: targets.length, skipped_active: skippedActive, not_found: notFound });
}

async function resetDevice(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  if (l.status === "revoked") throw new HttpError(409, "conflict", "Unrevoke the license first");
  await c.env.DB.batch([
    c.env.DB.prepare(
      // term clock is kept: activated_at / expires_at stay as they are
      "UPDATE licenses SET machine_hash = NULL, machine_parts_json = NULL, status = CASE WHEN status = 'active' THEN 'unused' ELSE status END WHERE id = ?1",
    ).bind(id),
    c.env.DB.prepare("UPDATE devices SET released_at = ?2 WHERE license_id = ?1 AND released_at IS NULL").bind(id, c.now),
  ]);
  await closeLicenseSocket(c.env, id, "reset");
  await audit(c, "reset_device", id, { was_status: l.status, machine: l.machine_hash ? l.machine_hash.slice(0, 10) : null });
  return json({ ok: true });
}

async function setTransfers(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  const b = await body(c.req);
  const v = b.value;
  if (typeof v !== "number" || !Number.isInteger(v) || v < 0 || v > 100) throw bad("value must be an integer 0-100");
  await c.env.DB.prepare("UPDATE licenses SET transfers_remaining = ?2 WHERE id = ?1").bind(id, v).run();
  await audit(c, "set_transfers", id, { was: l.transfers_remaining, now: v });
  return json({ ok: true, transfers_remaining: v, transfers_used: l.transfers_used });
}

async function extend(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  const b = await body(c.req);
  return json(await extendCore(c, l, Number(b.days)));
}

export async function extendCore(c: AC, l: LicenseRow, days: number): Promise<Record<string, unknown>> {
  const id = l.id;
  if (!Number.isInteger(days) || days < 1 || days > 3650) throw bad("days must be 1-3650");
  if (l.status === "revoked") throw new HttpError(409, "conflict", "Unrevoke the license first");
  if (l.plan === "lifetime") throw new HttpError(409, "conflict", "A lifetime license never expires");
  const add = days * 86400;
  if (l.activated_at === null) {
    // never redeemed: there is no term yet, so push the redeem-by date instead
    if (l.redeem_by === null) throw new HttpError(409, "conflict", "Key is not activated and has no redeem-by date");
    const rb = Math.max(l.redeem_by, c.now) + add;
    await c.env.DB.prepare("UPDATE licenses SET redeem_by = ?2, status = 'unused' WHERE id = ?1").bind(id, rb).run();
    await audit(c, "extend", id, { days, redeem_by: rb });
    return { ok: true, redeem_by: rb, status: "unused" };
  }
  const exp = Math.max(l.expires_at ?? c.now, c.now) + add;
  const status = l.machine_hash ? "active" : "unused";
  await c.env.DB.prepare("UPDATE licenses SET expires_at = ?2, status = ?3 WHERE id = ?1").bind(id, exp, status).run();
  await audit(c, "extend", id, { days, expires_at: exp });
  return { ok: true, expires_at: exp, status };
}

async function emailKey(c: AC, id: string) {
  const l = await getLicense(c.env, id);
  const b = await body(c.req);
  // Raw keys are never stored, so the caller supplies the key; it must match this license.
  const key = await normalizeKey(b.key);
  if (!key) throw bad("A valid key is required (raw keys are not stored)");
  const h = await hashKey(key, c.env.KEY_HMAC_SECRET);
  if (!(await timingSafeEqualStr(h, l.key_hash))) throw bad("That key does not belong to this license");
  if (l.emailed_at && b.confirm !== true) {
    throw new HttpError(409, "already_emailed", "This key was already e-mailed. Send confirm=true to send it again.");
  }
  const to = optEmail(b.to) ?? l.customer_email;
  if (providerConfigured(c.env) && !to) throw bad("No recipient e-mail address");
  const outcome = await deliverKey(c.env, l, key, to);
  await audit(c, "email_key", id, { mode: outcome.mode, status: outcome.status });
  return json({ ok: outcome.status !== "failed", email: outcome });
}

async function markEmailed(c: AC, id: string) {
  await getLicense(c.env, id);
  const b = await body(c.req);
  const to = optEmail(b.to);
  await c.env.DB.prepare("UPDATE licenses SET emailed_at = ?2, emailed_to = ?3 WHERE id = ?1").bind(id, c.now, to).run();
  await audit(c, "mark_emailed", id, null);
  return json({ ok: true });
}

// --- e-mail customers (service notices)

async function emailCustomers(c: AC, mode: string) {
  const b = await body(c.req);
  const subject = optStr(b.subject, 200, "subject");
  const text = optStr(b.body, 4000, "body");
  if (!subject || !text) throw bad("subject and body are required");
  const plan = b.plan ?? null;
  if (plan !== null && plan !== "" && !PLANS.includes(plan)) throw bad("bad plan");
  if (b.statuses !== undefined && (!Array.isArray(b.statuses) || b.statuses.some((s: unknown) => typeof s !== "string"))) throw bad("statuses must be a list");
  const rs = await selectRecipients(c.env, { plan: plan || null, statuses: b.statuses ?? null }, c.now);
  const provider = providerConfigured(c.env);
  if (mode === "preview") {
    return json({ count: rs.length, mode: provider ? "resend" : "manual", max_send: MAX_SEND, ...fallbackPack(c.env, rs, subject, text) });
  }
  if (!provider) throw new HttpError(409, "no_provider", "E-mail sending is not configured; use the BCC list or CSV instead.");
  if (b.confirm_count !== rs.length) throw new HttpError(409, "count_changed", `Confirm the recipient count (currently ${rs.length}).`);
  if (rs.length === 0) throw bad("No recipients");
  if (rs.length > MAX_SEND) throw bad(`At most ${MAX_SEND} recipients per send; narrow the plan/status filter or use the CSV.`);
  const res = await sendNotice(c.env, rs, subject, text);
  await audit(c, "email_customers", null, { subject, plan: plan || null, attempted: res.attempted, sent: res.sent, failed: res.failed });
  return json({ ok: res.failed === 0, ...res });
}

// --- announcements / releases

function parseAnnouncement(b: Record<string, any>, now: number) {
  const title = optStr(b.title, 120, "title");
  const text = optStr(b.body, 2000, "body");
  if (!title || !text) throw bad("title and body are required");
  const level = b.level ?? "info";
  if (!["info", "warning", "critical"].includes(level)) throw bad("level must be info, warning or critical");
  const startsAt = optEpoch(b.starts_at, "starts_at") ?? now;
  const expiresAt = optEpoch(b.expires_at, "expires_at");
  if (expiresAt !== null && expiresAt <= startsAt) throw bad("expires_at must be after starts_at");
  const plan = b.plan ?? null;
  if (plan !== null && plan !== "" && !PLANS.includes(plan)) throw bad("plan must be week, year, lifetime, custom or empty");
  return {
    title,
    body: text,
    level,
    url: optUrl(b.url, "url"),
    starts_at: startsAt,
    expires_at: expiresAt,
    min_version: optVersion(b.min_version, "min_version"),
    max_version: optVersion(b.max_version, "max_version"),
    plan: plan || null,
    enabled: b.enabled === false ? 0 : 1,
  };
}

async function announcements(c: AC, id: string | null) {
  const m = c.req.method;
  if (!id && m === "GET") {
    const r = await c.env.DB.prepare("SELECT * FROM announcements ORDER BY created_at DESC LIMIT 200").all();
    return json({ announcements: r.results, now: c.now });
  }
  if (!id && m === "POST") {
    const a = parseAnnouncement(await body(c.req), c.now);
    const aid = newId("a");
    await c.env.DB.prepare(
      `INSERT INTO announcements (id,title,body,level,url,starts_at,expires_at,min_version,max_version,plan,enabled,created_at,updated_at)
       VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?12)`,
    )
      .bind(aid, a.title, a.body, a.level, a.url, a.starts_at, a.expires_at, a.min_version, a.max_version, a.plan, a.enabled, c.now)
      .run();
    await audit(c, "announcement_create", aid, { title: a.title, level: a.level });
    let pushed = 0;
    if (a.enabled && a.starts_at <= c.now && (a.expires_at === null || a.expires_at > c.now)) {
      pushed = await broadcastAll(
        c.env,
        { type: "announcement", id: aid, level: a.level, title: a.title, body: a.body, ...(a.url ? { url: a.url } : {}), ...(a.min_version ? { min_version: a.min_version } : {}), ...(a.max_version ? { max_version: a.max_version } : {}), ...(a.plan ? { plan: a.plan } : {}) },
        { plan: a.plan, min_version: a.min_version, max_version: a.max_version },
      );
    }
    return json({ id: aid, pushed }, 201);
  }
  if (id && !/^a_[0-9a-f]{12}$/.test(id)) throw new HttpError(404, "not_found");
  const exists = id ? await c.env.DB.prepare("SELECT id FROM announcements WHERE id = ?1").bind(id).first() : null;
  if (id && !exists) throw new HttpError(404, "not_found", "Announcement not found");
  if (id && m === "PUT") {
    const a = parseAnnouncement(await body(c.req), c.now);
    await c.env.DB.prepare(
      `UPDATE announcements SET title=?2, body=?3, level=?4, url=?5, starts_at=?6, expires_at=?7, min_version=?8,
         max_version=?9, plan=?10, enabled=?11, updated_at=?12 WHERE id=?1`,
    )
      .bind(id, a.title, a.body, a.level, a.url, a.starts_at, a.expires_at, a.min_version, a.max_version, a.plan, a.enabled, c.now)
      .run();
    await audit(c, "announcement_update", id, { title: a.title });
    await broadcastAll(c.env, { type: "refresh" });
    return json({ ok: true });
  }
  if (id && m === "DELETE") {
    await c.env.DB.prepare("DELETE FROM announcements WHERE id = ?1").bind(id).run();
    await audit(c, "announcement_delete", id);
    await broadcastAll(c.env, { type: "refresh" });
    return json({ ok: true });
  }
  throw new HttpError(405, "method_not_allowed");
}

async function releases(c: AC) {
  if (c.req.method === "GET") {
    const r = await c.env.DB.prepare("SELECT * FROM releases ORDER BY id DESC LIMIT 20").all();
    return json({ current: (r.results as any[])[0] ?? null, history: r.results });
  }
  if (c.req.method === "PUT" || c.req.method === "POST") {
    const b = await body(c.req);
    const latest = optVersion(b.latest_version, "latest_version");
    if (!latest) throw bad("latest_version is required");
    const minSup = optVersion(b.min_supported, "min_supported");
    const url = optUrl(b.download_url, "download_url");
    const notes = optStr(b.notes, 4000, "notes");
    const enforceAfter = optEpoch(b.enforce_after, "enforce_after");
    await c.env.DB.prepare(
      "INSERT INTO releases (latest_version, min_supported, download_url, notes, mandatory, created_at, enforce_after) VALUES (?1,?2,?3,?4,?5,?6,?7)",
    )
      .bind(latest, minSup, url, notes, b.mandatory === true ? 1 : 0, c.now, enforceAfter)
      .run();
    await audit(c, "release_update", latest, { min_supported: minSup, mandatory: b.mandatory === true, enforce_after: enforceAfter });
    await broadcastAll(c.env, { type: "refresh" });
    return json({ ok: true }, 201);
  }
  throw new HttpError(405, "method_not_allowed");
}

async function auditLog(c: AC) {
  const limit = Math.min(200, Math.max(1, parseInt(c.url.searchParams.get("limit") || "100", 10) || 100));
  const offset = Math.max(0, parseInt(c.url.searchParams.get("offset") || "0", 10) || 0);
  const r = await c.env.DB.prepare(
    `SELECT id, ts, actor, action, target, detail_json, ip_hash FROM admin_audit ORDER BY id DESC LIMIT ${limit} OFFSET ${offset}`,
  ).all();
  return json({ entries: r.results });
}

// ------------------------------------------------------------ admin token rotation

const adminTokenHash = (env: Env, token: string) => hashKey("admin-token-v1:" + token, env.KEY_HMAC_SECRET);

async function rotateAdminToken(c: AC) {
  // Hard limit (global, not per IP): 5 rotations per hour.
  const wait = await hit(c.env, "adminrotate", 3600, 5);
  if (wait) throw new HttpError(429, "rate_limited", "Too many token rotations", { "retry-after": String(wait) });
  const raw = new Uint8Array(32);
  crypto.getRandomValues(raw);
  const token = b64u(raw);
  const country = (c.req.headers.get("cf-ipcountry") || "").slice(0, 2).toUpperCase() || null;
  // one active credential: replace any previous one atomically
  await c.env.DB.batch([
    c.env.DB.prepare("DELETE FROM admin_credentials"),
    c.env.DB.prepare("INSERT INTO admin_credentials (token_hash, created_at, created_by_ip_country) VALUES (?1,?2,?3)").bind(
      await adminTokenHash(c.env, token),
      c.now,
      country,
    ),
  ]);
  await audit(c, "rotate_admin_token", null, { country }); // never the token itself
  return json({ token, note: "Shown once. The previous token no longer works." }, 200);
}

/** True when `presented` is the current admin token (a DB credential, if any, replaces the ADMIN_TOKEN secret). */
async function adminTokenValid(env: Env, presented: string): Promise<boolean> {
  if (!presented) return false;
  const cred = await env.DB.prepare("SELECT token_hash FROM admin_credentials ORDER BY id DESC LIMIT 1").first<{ token_hash: string }>();
  if (cred) return ctEqual(await adminTokenHash(env, presented), cred.token_hash);
  const configured = !!env.ADMIN_TOKEN && env.ADMIN_TOKEN.length >= 16;
  return (await timingSafeEqualStr(presented, configured ? env.ADMIN_TOKEN : "disabled")) && configured;
}

// --------------------------------------------------------------------- router

async function route(c: AC, path: string): Promise<Response> {
  const m = c.req.method;
  const seg = path.split("/").filter(Boolean); // after /admin/api
  const s0 = seg[0];
  const q = c.url.searchParams;

  if (s0 === "config" && m === "GET") {
    return json({
      email_mode: providerConfigured(c.env) ? "resend" : "template",
      support_email: c.env.SUPPORT_EMAIL || null,
      download_url: c.env.DOWNLOAD_URL || null,
      publisher: c.env.PUBLISHER_NAME || "Arth",
      product: c.env.PRODUCT_NAME || "LeadGen",
      offline_grace_days: num(c.env.OFFLINE_GRACE_DAYS, 7),
      auto_revoke_on_refund: (c.env.AUTO_REVOKE_ON_REFUND ?? "true").toLowerCase() !== "false" && c.env.AUTO_REVOKE_ON_REFUND !== "0",
      server_time: c.now,
    });
  }
  if (s0 === "stats") {
    if (m !== "GET") throw new HttpError(405, "method_not_allowed");
    const sub = seg[1];
    if (sub === "overview") return json(await overview(c.env, c.now));
    if (sub === "series") return json(await series(c.env, c.now, parseInt(q.get("days") || "30", 10) || 30));
    if (sub === "heavy-users") return json(await heavyUsers(c.env, c.now));
    if (sub === "versions" || sub === "countries" || sub === "usage") {
      const o = await overview(c.env, c.now);
      return json({ versions: o.versions, countries: o.countries, usage: o.usage }[sub]);
    }
  }
  if (s0 === "devices" && seg[1] === "remove-inactive" && seg.length === 2 && m === "POST") return removeDevices(c, { ...(await body(c.req)), all_inactive: true }, null);
  if (s0 === "devices" && seg.length === 2 && m === "DELETE" && /^[0-9]{1,12}$/.test(seg[1])) {
    const b = await body(c.req);
    if (q.get("confirm") === "true") b.confirm = true;
    return removeDevices(c, b, parseInt(seg[1], 10));
  }
  if (s0 === "devices" && m === "GET") {
    const limit = Math.min(200, Math.max(1, parseInt(q.get("limit") || "50", 10) || 50));
    const offset = Math.max(0, parseInt(q.get("offset") || "0", 10) || 0);
    return json(await deviceList(c.env, c.now, q.get("active") || "all", limit, offset, q.get("include_inactive") === "1"));
  }
  if (s0 === "licenses") {
    if (seg.length === 1) {
      if (m === "GET") return listLicenses(c);
    }
    if (seg.length === 2 && seg[1] === "generate" && m === "POST") return generate(c);
    if (seg.length === 2 && seg[1] === "bulk-entitlements" && m === "POST") return bulkEntitlements(c);
    if (seg.length === 3 && seg[2] === "entitlements" && m === "PATCH") return patchEntitlements(c, seg[1]);
    if (seg.length === 2 && seg[1] === "bulk-delete" && m === "POST") return deleteLicenses(c, await body(c.req), null);
    if (seg.length === 2 && m === "DELETE") {
      if (!LIC_ID_RE.test(seg[1])) throw new HttpError(404, "not_found", "License not found");
      const b = await body(c.req);
      const qp = c.url.searchParams;
      if (qp.get("confirm") === "true") b.confirm = true;
      if (qp.get("include_active") === "true") b.include_active = true;
      return deleteLicenses(c, b, seg[1]);
    }
    if (seg.length === 2) {
      if (m === "GET") return licenseDetail(c, seg[1]);
      if (m === "PATCH") return patchLicense(c, seg[1]);
    }
    if (seg.length === 3 && m === "POST") {
      const id = seg[1];
      switch (seg[2]) {
        case "revoke":
          return revoke(c, id);
        case "unrevoke":
          return unrevoke(c, id);
        case "reset-device":
          return resetDevice(c, id);
        case "transfers":
          return setTransfers(c, id);
        case "extend":
          return extend(c, id);
        case "email":
          return emailKey(c, id);
        case "mark-emailed":
          return markEmailed(c, id);
      }
    }
  }
  if (s0 === "admin-token" && seg[1] === "rotate" && seg.length === 2) {
    if (m !== "POST") throw new HttpError(405, "method_not_allowed");
    return await rotateAdminToken(c);
  }
  {
    const r = await routeExt(c, seg);
    if (r) return r;
  }
  if (s0 === "email-template" && m === "POST") {
    // Render-only helper for the dashboard's "generated keys" dialog (no key is stored or logged).
    const b = await body(c.req);
    const key = await normalizeKey(b.key);
    if (!key || !PLANS.includes(b.plan)) throw bad("key and plan are required");
    const tsec = b.plan === "custom" ? parseTerm(b) : null;
    return json({ email: renderKeyEmail(c.env, { key, plan: b.plan, term_seconds: tsec, redeem_by: optEpoch(b.redeem_by, "redeem_by"), customer_name: optStr(b.customer_name, 120, "customer_name") }) });
  }
  if (s0 === "announcements") {
    return announcements(c, seg[1] ?? null);
  }
  if (s0 === "releases") return releases(c);
  if (s0 === "settings") {
    if (m === "GET") return json({ check_interval_seconds: await getCheckInterval(c.env), min: INTERVAL_MIN, max: INTERVAL_MAX, default: INTERVAL_DEFAULT });
    if (m === "PUT") {
      const b = await body(c.req);
      if (typeof b.check_interval_seconds !== "number" || !Number.isFinite(b.check_interval_seconds)) throw bad("check_interval_seconds must be a number");
      const v = await setCheckInterval(c.env, b.check_interval_seconds, c.now);
      await audit(c, "settings_update", "check_interval_seconds", { value: v });
      return json({ check_interval_seconds: v, clamped: v !== Math.round(b.check_interval_seconds) });
    }
    throw new HttpError(405, "method_not_allowed");
  }
  if (s0 === "live" && m === "GET") return json(await liveStats(c.env));
  if (s0 === "email-optouts") {
    if (m === "GET") return json({ entries: (await c.env.DB.prepare("SELECT * FROM email_optout ORDER BY ts DESC LIMIT 500").all()).results });
    if (m === "POST") {
      const b = await body(c.req);
      const e = optEmail(b.email, "email");
      if (!e) throw bad("email is required");
      await c.env.DB.prepare("INSERT OR REPLACE INTO email_optout (email, ts, reason) VALUES (?1,?2,?3)").bind(e.toLowerCase(), c.now, optStr(b.reason, 200, "reason")).run();
      await audit(c, "email_optout_add", null, null);
      return json({ ok: true }, 201);
    }
  }
  if (s0 === "email-customers" && m === "POST" && (seg[1] === "preview" || seg[1] === "send")) return emailCustomers(c, seg[1]);
  if (s0 === "audit" && m === "GET") return auditLog(c);
  if (s0 === "email-log" && m === "GET") {
    const r = await c.env.DB.prepare("SELECT * FROM email_log ORDER BY id DESC LIMIT 100").all();
    return json({ entries: r.results });
  }
  throw new HttpError(404, "not_found", "No such endpoint");
}

export async function handleAdmin(req: Request, env: Env, url: URL): Promise<Response> {
  const now = nowSec();
  try {
    const origin = req.headers.get("origin");
    if (origin && origin !== url.origin) throw new HttpError(403, "forbidden", "Cross-origin requests are not allowed");
    const ipHash = await shortHash(req.headers.get("cf-connecting-ip") || "unknown", env.KEY_HMAC_SECRET, "ip");
    const c: AC = { env, req, url, now, ipHash };

    const wait = await hit(env, "admin:" + ipHash, 60, num(env.ADMIN_RATE_PER_MIN, 120));
    if (wait) throw new HttpError(429, "rate_limited", "Too many requests", { "retry-after": String(wait) });
    if ((await peek(env, "adminfail:" + ipHash, 900)) >= 10) {
      throw new HttpError(429, "rate_limited", "Too many failed attempts", { "retry-after": "900" });
    }
    const auth = req.headers.get("authorization") || "";
    const presented = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
    const ok = await adminTokenValid(env, presented);
    if (!ok) {
      await hit(env, "adminfail:" + ipHash, 900, 1_000_000);
      await c.env.DB.prepare("INSERT INTO admin_audit (ts, actor, action, target, detail_json, ip_hash) VALUES (?1,'anonymous','auth_failed',NULL,NULL,?2)")
        .bind(now, ipHash)
        .run();
      throw new HttpError(401, "unauthorized", "Invalid or missing admin token", { "www-authenticate": "Bearer" });
    }
    const path = url.pathname.replace(/^\/admin\/api/, "");
    return await route(c, path);
  } catch (e) {
    if (e instanceof HttpError) {
      return json({ error: { code: e.code, message: e.message } }, e.status, e.headers);
    }
    log("error", "admin unhandled", { path: url.pathname, err: String((e as Error)?.message ?? e) });
    return json({ error: { code: "server_error", message: "Unexpected server error" } }, 500);
  }
}
