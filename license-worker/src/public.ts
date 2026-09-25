import { loadContent } from "./content";
import { getCheckInterval } from "./settings";
import { parseStored } from "./entitlements";
import { hashKey, normalizeKey, shortHash } from "./keys";
import { machinesMatch } from "./match";
import { hit, peek } from "./ratelimit";
import { signToken, verifyToken } from "./tokens";
import type { Env, LicenseRow, Machine } from "./types";
import { VERSION_RE, cmpVersion, termSeconds, dayString, json, log, nowSec, readTextCapped } from "./util";

const MAX_BODY = 16 * 1024;
const HEX64 = /^[0-9a-f]{64}$/;
const PART_KEY = /^[a-z_]{1,16}$/;
export const FEATURES = ["core", "whatsapp", "email", "scheduler", "multi_account"];

const ERRORS: Record<string, { status: number; message: string }> = {
  bad_key_format: { status: 400, message: "That license key is not in the expected format." },
  bad_request: { status: 400, message: "The request was not valid." },
  bad_token: { status: 400, message: "The license token is not valid." },
  key_not_found: { status: 404, message: "That license key was not recognised." },
  key_already_used: { status: 403, message: "This license key is already in use on another computer." },
  revoked: { status: 403, message: "This license has been revoked." },
  expired: { status: 403, message: "This license has expired." },
  no_transfers_left: { status: 403, message: "This license has no transfers left. Contact support to move it to another computer." },
  machine_mismatch: { status: 403, message: "This license is not active on this computer." },
  update_required: { status: 426, message: "Please update the app to activate a license." },
  rate_limited: { status: 429, message: "Too many requests. Please try again later." },
  server_error: { status: 500, message: "Unexpected server error." },
};

export function errorResponse(code: string, extra: Record<string, string> = {}): Response {
  const e = ERRORS[code] ?? ERRORS.server_error;
  return json({ error: { code, message: e.message } }, e.status, extra);
}

class Reject extends Error {
  constructor(
    public code: string,
    public retryAfter?: number,
  ) {
    super(code);
  }
}

const num = (v: string | undefined, d: number) => {
  const n = parseInt(v ?? "", 10);
  return Number.isFinite(n) && n > 0 ? n : d;
};

// ---------------------------------------------------------------- validation

async function readJson(req: Request): Promise<Record<string, any>> {
  const text = await readTextCapped(req, MAX_BODY);
  if (text === null) throw new Reject("bad_request");
  let v: unknown;
  try {
    v = JSON.parse(text);
  } catch {
    throw new Reject("bad_request");
  }
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new Reject("bad_request");
  return v as Record<string, any>;
}

function parseMachine(v: any): Machine {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new Reject("bad_request");
  const id = typeof v.id_hash === "string" ? v.id_hash.toLowerCase() : "";
  if (!HEX64.test(id)) throw new Reject("bad_request");
  const parts: Record<string, string> = {};
  const raw = v.parts ?? {};
  if (typeof raw !== "object" || Array.isArray(raw)) throw new Reject("bad_request");
  const keys = Object.keys(raw);
  if (keys.length > 8) throw new Reject("bad_request");
  for (const k of keys) {
    const val = typeof raw[k] === "string" ? raw[k].toLowerCase() : "";
    if (!PART_KEY.test(k) || !HEX64.test(val)) throw new Reject("bad_request");
    parts[k] = val;
  }
  return { id_hash: id, parts };
}

function parseAppVersion(v: unknown): string | null {
  if (v === undefined || v === null || v === "") return null;
  if (typeof v !== "string" || !VERSION_RE.test(v)) throw new Reject("bad_request");
  return v;
}

export interface Usage {
  launches_since_last?: number;
  active_days_30?: number;
  leads_total?: number;
  leads_added_since_last?: number;
  messages_sent_since_last?: number;
  messages_failed_since_last?: number;
  projects_count?: number;
  whatsapp_accounts?: number;
  email_accounts?: number;
  os?: string;
  app_version?: string;
}
const USAGE_INTS = [
  "launches_since_last",
  "active_days_30",
  "leads_total",
  "leads_added_since_last",
  "messages_sent_since_last",
  "messages_failed_since_last",
  "projects_count",
  "whatsapp_accounts",
  "email_accounts",
] as const;

/** Untrusted counters: keep known fields only, integers 0..1e9, short printable strings. */
export function sanitizeUsage(v: unknown): Usage | null {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const o = v as Record<string, unknown>;
  const out: Usage = {};
  for (const k of USAGE_INTS) {
    const x = o[k];
    if (typeof x === "number" && Number.isInteger(x) && x >= 0 && x <= 1e9) out[k] = x;
  }
  for (const k of ["os", "app_version"] as const) {
    const x = o[k];
    if (typeof x === "string") {
      const clean = x.replace(/[\u0000-\u001f\u007f<>]/g, "").slice(0, 32);
      if (clean) out[k] = clean;
    }
  }
  return Object.keys(out).length ? out : null;
}

// ------------------------------------------------------------------ context

interface Ctx {
  env: Env;
  now: number;
  ipHash: string;
  country: string | null;
}

async function makeCtx(req: Request, env: Env): Promise<Ctx> {
  const ip = req.headers.get("cf-connecting-ip") || "unknown";
  const c = (req.headers.get("cf-ipcountry") || "").toUpperCase();
  return {
    env,
    now: nowSec(),
    ipHash: await shortHash(ip, env.KEY_HMAC_SECRET, "ip"),
    country: /^[A-Z]{2}$/.test(c) ? c : null,
  };
}

async function ipGate(c: Ctx) {
  const wait = await hit(c.env, "ip:" + c.ipHash, 60, num(c.env.RATE_IP_PER_MIN, 30));
  if (wait) throw new Reject("rate_limited", wait);
  const lock = num(c.env.FAIL_LOCK_PER_HOUR, 20);
  if ((await peek(c.env, "fail:" + c.ipHash, 3600)) >= lock) throw new Reject("rate_limited", 600);
}

async function noteFailure(c: Ctx) {
  await hit(c.env, "fail:" + c.ipHash, 3600, 1_000_000);
}

async function logEvent(
  c: Ctx,
  licenseId: string | null,
  event: string,
  machineHash: string | null,
  appVersion: string | null,
  result: string,
) {
  await c.env.DB.prepare(
    `INSERT INTO activation_log (license_id, ts, event, machine_hash, ip_hash, country, app_version, result)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)`,
  )
    .bind(licenseId, c.now, event, machineHash, c.ipHash, c.country, appVersion, result)
    .run();
}

// ------------------------------------------------------------------ license

/** Lazy status transitions: active past expiry -> expired; unused past redeem_by -> expired. */
export async function refreshStatus(env: Env, lic: LicenseRow, now: number): Promise<LicenseRow> {
  let expire = false;
  if (lic.status === "active" && lic.expires_at !== null && lic.expires_at <= now) expire = true;
  if (lic.status === "unused" && lic.activated_at === null && lic.redeem_by !== null && lic.redeem_by <= now)
    expire = true;
  // released by an admin reset but the term clock kept running: a lapsed term must not be re-bound
  if (lic.status === "unused" && lic.activated_at !== null && lic.expires_at !== null && lic.expires_at <= now)
    expire = true;
  if (expire) {
    await env.DB.prepare("UPDATE licenses SET status = 'expired' WHERE id = ?1 AND status IN ('active','unused')")
      .bind(lic.id)
      .run();
    return { ...lic, status: "expired" };
  }
  return lic;
}

async function buildSuccess(
  c: Ctx,
  lic: LicenseRow,
  parts: Record<string, string>,
  appVersion: string | null,
): Promise<Response> {
  const { env, now } = c;
  const ent = parseStored(lic.entitlements_json);
  const grace = ent.policy.offline_grace_days ?? num(env.OFFLINE_GRACE_DAYS, 7);
  const planRow = lic.plan_id ? await env.DB.prepare("SELECT name FROM plans WHERE id = ?1").bind(lic.plan_id).first<{ name: string }>() : null;
  const planName = planRow?.name ?? null;
  const token = await signToken(env.SIGNING_PRIVATE_KEY, {
    v: 1,
    license_id: lic.id,
    plan: lic.plan,
    plan_name: planName,
    ent,
    machine_hash: lic.machine_hash,
    parts,
    issued_at: now,
    // offline grace never extends a custom license past its own expiry
    token_expires_at:
      lic.plan === "custom" && lic.expires_at !== null ? Math.min(now + grace * 86400, lic.expires_at) : now + grace * 86400,
    license_expires_at: lic.expires_at,
    features: FEATURES,
    engine_key: env.ENGINE_KEY,
    offline_grace_days: grace,
  });
  const { announcements, release } = await loadContent(env, lic.plan, appVersion, now);
  return json({
    token,
    license: {
      plan: lic.plan,
      plan_name: planName,
      entitlements: ent,
      status: "active",
      activated_at: lic.activated_at,
      expires_at: lic.expires_at,
      transfers_remaining: lic.transfers_remaining,
      ...(lic.plan === "custom" ? { term_seconds: lic.term_seconds } : {}),
    },
    announcements,
    release,
    check_interval_seconds: await getCheckInterval(env),
    server_time: now,
  });
}

/** Records the heartbeat: license + device last-seen, daily rollup, optional usage snapshot. */
async function recordSeen(
  c: Ctx,
  lic: LicenseRow,
  deviceId: number,
  machine: Machine,
  updateMachine: boolean,
  appVersion: string | null,
  usage: Usage | null,
  statsOptIn: boolean,
) {
  const { env, now } = c;
  const os = usage?.os ?? null;
  const stmts: D1PreparedStatement[] = [
    env.DB.prepare(
      `UPDATE licenses SET last_seen_at = ?2, last_country = COALESCE(?3, last_country),
         app_version = COALESCE(?4, app_version), os = COALESCE(?5, os), stats_opt_in = ?6,
         usage_json = CASE WHEN ?6 = 1 THEN COALESCE(?7, usage_json) ELSE NULL END,
         machine_hash = CASE WHEN ?8 = 1 THEN ?9 ELSE machine_hash END,
         machine_parts_json = CASE WHEN ?8 = 1 THEN ?10 ELSE machine_parts_json END
       WHERE id = ?1`,
    ).bind(
      lic.id,
      now,
      c.country,
      appVersion,
      os,
      statsOptIn ? 1 : 0,
      usage ? JSON.stringify(usage) : null,
      updateMachine ? 1 : 0,
      machine.id_hash,
      JSON.stringify(machine.parts),
    ),
    env.DB.prepare(
      `UPDATE devices SET last_seen = ?2, country = COALESCE(?3, country), app_version = COALESCE(?4, app_version),
         os = COALESCE(?5, os),
         machine_hash = CASE WHEN ?6 = 1 THEN ?7 ELSE machine_hash END,
         parts_json = CASE WHEN ?6 = 1 THEN ?8 ELSE parts_json END
       WHERE id = ?1`,
    ).bind(
      deviceId,
      now,
      c.country,
      appVersion,
      os,
      updateMachine ? 1 : 0,
      machine.id_hash,
      JSON.stringify(machine.parts),
    ),
    env.DB.prepare(
      `INSERT INTO usage_daily (day, device_id, license_id, heartbeats, launches, leads_added, messages_sent,
         messages_failed, leads_total, opted_in)
       VALUES (?1, ?2, ?3, 1, ?4, ?5, ?6, ?7, ?8, ?9)
       ON CONFLICT(day, device_id) DO UPDATE SET
         heartbeats = heartbeats + 1,
         launches = launches + excluded.launches,
         leads_added = leads_added + excluded.leads_added,
         messages_sent = messages_sent + excluded.messages_sent,
         messages_failed = messages_failed + excluded.messages_failed,
         leads_total = CASE WHEN excluded.opted_in = 1 THEN excluded.leads_total ELSE leads_total END,
         opted_in = MAX(opted_in, excluded.opted_in)`,
    ).bind(
      dayString(now),
      deviceId,
      lic.id,
      usage?.launches_since_last ?? 0,
      usage?.leads_added_since_last ?? 0,
      usage?.messages_sent_since_last ?? 0,
      usage?.messages_failed_since_last ?? 0,
      usage?.leads_total ?? 0,
      statsOptIn ? 1 : 0,
    ),
  ];
  if (usage) {
    stmts.push(
      env.DB.prepare(
        `INSERT INTO usage_reports (device_id, license_id, ts, launches_since_last, active_days_30, leads_total,
           leads_added_since_last, messages_sent_since_last, messages_failed_since_last, projects_count,
           whatsapp_accounts, email_accounts, os, app_version)
         VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14)`,
      ).bind(
        deviceId,
        lic.id,
        now,
        usage.launches_since_last ?? null,
        usage.active_days_30 ?? null,
        usage.leads_total ?? null,
        usage.leads_added_since_last ?? null,
        usage.messages_sent_since_last ?? null,
        usage.messages_failed_since_last ?? null,
        usage.projects_count ?? null,
        usage.whatsapp_accounts ?? null,
        usage.email_accounts ?? null,
        usage.os ?? null,
        usage.app_version ?? null,
      ),
    );
  }
  await env.DB.batch(stmts);
}

async function currentDevice(env: Env, licenseId: string): Promise<number | null> {
  const r = await env.DB.prepare(
    "SELECT id FROM devices WHERE license_id = ?1 AND released_at IS NULL ORDER BY id DESC LIMIT 1",
  )
    .bind(licenseId)
    .first<{ id: number }>();
  return r?.id ?? null;
}

// ---------------------------------------------------------------- handlers

async function handleActivate(req: Request, env: Env): Promise<Response> {
  const c = await makeCtx(req, env);
  await ipGate(c);
  const body = await readJson(req);
  const machine = parseMachine(body.machine);
  const appVersion = parseAppVersion(body.app_version);
  const optIn = body.stats_opt_in === true;

  const key = await normalizeKey(body.key);
  if (!key) {
    await noteFailure(c);
    await logEvent(c, null, "activate", machine.id_hash, appVersion, "bad_key_format");
    throw new Reject("bad_key_format");
  }
  const keyHash = await hashKey(key, env.KEY_HMAC_SECRET);
  const kw = await hit(env, "key:" + keyHash.slice(0, 24), 60, num(env.RATE_KEY_PER_MIN, 10));
  if (kw) throw new Reject("rate_limited", kw);

  let lic = await env.DB.prepare("SELECT * FROM licenses WHERE key_hash = ?1").bind(keyHash).first<LicenseRow>();
  if (!lic) {
    await noteFailure(c);
    await logEvent(c, null, "activate", machine.id_hash, appVersion, "key_not_found");
    throw new Reject("key_not_found");
  }
  lic = await refreshStatus(env, lic, c.now);

  const fail = async (code: string): Promise<never> => {
    await logEvent(c, lic!.id, "activate", machine.id_hash, appVersion, code);
    throw new Reject(code);
  };
  if (lic.status === "revoked") await fail("revoked");
  if (lic.status === "expired") await fail("expired");

  let deviceId: number | null = null;
  let updateMachine = false;

  if (lic.status === "unused") {
    // NEW activations from an app older than the minimum are refused (validate never is: the app must still learn about the update)
    if (appVersion) {
      const minSup = await env.DB.prepare("SELECT min_supported FROM releases ORDER BY id DESC LIMIT 1").first<{ min_supported: string | null }>();
      const entMin = parseStored(lic.entitlements_json).policy.min_app_version;
      if ((minSup?.min_supported && cmpVersion(appVersion, minSup.min_supported) < 0) || (entMin && cmpVersion(appVersion, entMin) < 0)) await fail("update_required");
    }
    const term = termSeconds(lic);
    const expiresAt = term === null || term === undefined ? null : c.now + term;
    const res = await env.DB.prepare(
      `UPDATE licenses SET status = 'active', machine_hash = ?2, machine_parts_json = ?3,
         activated_at = COALESCE(activated_at, ?4), expires_at = CASE WHEN activated_at IS NULL THEN ?5 ELSE expires_at END,
         activation_count = activation_count + 1
       WHERE id = ?1 AND status = 'unused'`,
    )
      .bind(lic.id, machine.id_hash, JSON.stringify(machine.parts), c.now, expiresAt)
      .run();
    if (res.meta.changes === 1) {
      const dev = await env.DB.prepare(
        `INSERT INTO devices (license_id, machine_hash, parts_json, first_seen, last_seen, country, app_version)
         VALUES (?1, ?2, ?3, ?4, ?4, ?5, ?6)`,
      )
        .bind(lic.id, machine.id_hash, JSON.stringify(machine.parts), c.now, c.country, appVersion)
        .run();
      deviceId = dev.meta.last_row_id;
      lic = (await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(lic.id).first<LicenseRow>())!;
    } else {
      // lost the race: fall through to the "already active" branches
      lic = (await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(lic.id).first<LicenseRow>())!;
      lic = await refreshStatus(env, lic, c.now);
    }
  }

  if (deviceId === null) {
    if (lic.status !== "active") await fail(lic.status === "revoked" ? "revoked" : "expired");
    const stored = lic.machine_parts_json ? JSON.parse(lic.machine_parts_json) : {};
    if (!machinesMatch(lic.machine_hash, stored, machine.id_hash, machine.parts)) await fail("key_already_used");
    updateMachine = !!lic.machine_hash && lic.machine_hash !== machine.id_hash;
    deviceId = await currentDevice(env, lic.id);
    if (deviceId === null) {
      const dev = await env.DB.prepare(
        `INSERT INTO devices (license_id, machine_hash, parts_json, first_seen, last_seen, country, app_version)
         VALUES (?1, ?2, ?3, ?4, ?4, ?5, ?6)`,
      )
        .bind(lic.id, machine.id_hash, JSON.stringify(machine.parts), c.now, c.country, appVersion)
        .run();
      deviceId = dev.meta.last_row_id;
    }
    await env.DB.prepare("UPDATE licenses SET activation_count = activation_count + 1 WHERE id = ?1")
      .bind(lic.id)
      .run();
  }

  await recordSeen(c, lic, deviceId!, machine, updateMachine, appVersion, null, optIn);
  await logEvent(c, lic.id, "activate", machine.id_hash, appVersion, "ok");
  const stored = updateMachine ? machine : { id_hash: lic.machine_hash!, parts: JSON.parse(lic.machine_parts_json || "{}") };
  const outLic = { ...lic, machine_hash: stored.id_hash };
  return buildSuccess(c, outLic, stored.parts, appVersion);
}

async function handleValidate(req: Request, env: Env): Promise<Response> {
  const c = await makeCtx(req, env);
  await ipGate(c);
  const body = await readJson(req);
  const machine = parseMachine(body.machine);
  const appVersion = parseAppVersion(body.app_version);
  const usageIn = body.usage === undefined || body.usage === null ? null : sanitizeUsage(body.usage);

  const payload = await verifyToken(env.SIGNING_PRIVATE_KEY, body.token);
  if (!payload || typeof payload.license_id !== "string" || payload.license_id.length > 64) {
    await noteFailure(c);
    throw new Reject("bad_token");
  }
  const kw = await hit(env, "key:" + payload.license_id, 60, num(env.RATE_KEY_PER_MIN, 10));
  if (kw) throw new Reject("rate_limited", kw);

  let lic = await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(payload.license_id).first<LicenseRow>();
  if (!lic) {
    await noteFailure(c);
    throw new Reject("bad_token");
  }
  lic = await refreshStatus(env, lic, c.now);
  const fail = async (code: string): Promise<never> => {
    await logEvent(c, lic!.id, "validate", machine.id_hash, appVersion, code);
    throw new Reject(code);
  };
  if (lic.status === "revoked") await fail("revoked");
  if (lic.status === "expired") await fail("expired");
  if (lic.status !== "active") await fail("machine_mismatch");
  const stored = lic.machine_parts_json ? JSON.parse(lic.machine_parts_json) : {};
  if (!machinesMatch(lic.machine_hash, stored, machine.id_hash, machine.parts)) await fail("machine_mismatch");

  const updateMachine = !!lic.machine_hash && lic.machine_hash !== machine.id_hash;
  let deviceId = await currentDevice(env, lic.id);
  if (deviceId === null) {
    const dev = await env.DB.prepare(
      `INSERT INTO devices (license_id, machine_hash, parts_json, first_seen, last_seen, country, app_version)
       VALUES (?1, ?2, ?3, ?4, ?4, ?5, ?6)`,
    )
      .bind(lic.id, lic.machine_hash, lic.machine_parts_json, c.now, c.country, appVersion)
      .run();
    deviceId = dev.meta.last_row_id;
  }
  const usage = usageIn;
  await recordSeen(c, lic, deviceId, machine, updateMachine, appVersion, usage, usage !== null);
  const eff = updateMachine ? machine : { id_hash: lic.machine_hash!, parts: stored };
  return buildSuccess(c, { ...lic, machine_hash: eff.id_hash }, eff.parts, appVersion);
}

async function handleDeactivate(req: Request, env: Env): Promise<Response> {
  const c = await makeCtx(req, env);
  await ipGate(c);
  const body = await readJson(req);
  const machine = parseMachine(body.machine);
  const appVersion = parseAppVersion(body.app_version);

  const payload = await verifyToken(env.SIGNING_PRIVATE_KEY, body.token);
  if (!payload || typeof payload.license_id !== "string" || payload.license_id.length > 64) {
    await noteFailure(c);
    throw new Reject("bad_token");
  }
  const kw = await hit(env, "key:" + payload.license_id, 60, num(env.RATE_KEY_PER_MIN, 10));
  if (kw) throw new Reject("rate_limited", kw);

  let lic = await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(payload.license_id).first<LicenseRow>();
  if (!lic) {
    await noteFailure(c);
    throw new Reject("bad_token");
  }
  lic = await refreshStatus(env, lic, c.now);
  const fail = async (code: string): Promise<never> => {
    await logEvent(c, lic!.id, "deactivate", machine.id_hash, appVersion, code);
    throw new Reject(code);
  };
  if (lic.status === "revoked") await fail("revoked");
  if (lic.status === "expired") await fail("expired");
  if (lic.status !== "active") await fail("machine_mismatch");
  const stored = lic.machine_parts_json ? JSON.parse(lic.machine_parts_json) : {};
  if (!machinesMatch(lic.machine_hash, stored, machine.id_hash, machine.parts)) await fail("machine_mismatch");
  if (lic.transfers_remaining <= 0) await fail("no_transfers_left");

  // Atomic: only one concurrent deactivate can win the decrement. Term clock (activated_at/expires_at) is untouched.
  const res = await env.DB.prepare(
    `UPDATE licenses SET machine_hash = NULL, machine_parts_json = NULL, status = 'unused',
       transfers_remaining = transfers_remaining - 1, transfers_used = transfers_used + 1
     WHERE id = ?1 AND status = 'active' AND machine_hash = ?2 AND transfers_remaining > 0`,
  )
    .bind(lic.id, lic.machine_hash)
    .run();
  if (res.meta.changes !== 1) await fail("machine_mismatch");
  await env.DB.prepare("UPDATE devices SET released_at = ?2 WHERE license_id = ?1 AND released_at IS NULL")
    .bind(lic.id, c.now)
    .run();
  await logEvent(c, lic.id, "deactivate", machine.id_hash, appVersion, "ok");
  return json({ ok: true, transfers_remaining: lic.transfers_remaining - 1 });
}

export async function handlePublic(req: Request, env: Env, path: string): Promise<Response> {
  if (req.method !== "POST") return errorResponse("bad_request", { allow: "POST" });
  try {
    if (path === "/v1/activate") return await handleActivate(req, env);
    if (path === "/v1/validate") return await handleValidate(req, env);
    if (path === "/v1/deactivate") return await handleDeactivate(req, env);
    return errorResponse("bad_request");
  } catch (e) {
    if (e instanceof Reject) {
      log("info", "reject", { path, code: e.code });
      return errorResponse(e.code, e.retryAfter ? { "retry-after": String(e.retryAfter) } : {});
    }
    log("error", "unhandled", { path, err: String((e as Error)?.message ?? e) });
    return errorResponse("server_error");
  }
}
