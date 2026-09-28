import { VERSION_RE } from "./util";

export const LIMIT_KEYS = ["leads_per_day", "leads_per_month", "searches_per_day", "messages_per_day", "whatsapp_accounts", "email_accounts", "projects", "ai_generations_per_day"] as const;
export const FEATURE_KEYS = ["schedules", "rotation", "enrichment", "import", "export", "google_signin", "live_announcements", "campaigns", "ai_byok"] as const;
export const MAX_LIMIT = 1_000_000_000;

export interface Entitlements {
  v: 1;
  limits: Record<(typeof LIMIT_KEYS)[number], number | null>;
  features: Record<(typeof FEATURE_KEYS)[number], boolean>;
  policy: { min_app_version: string | null; offline_grace_days: number | null; expiry_grace_days: number };
}
/** Partial input as accepted from the admin API (validated). */
export type EntitlementsPatch = { v?: 1; limits?: Record<string, number | null>; features?: Record<string, boolean>; policy?: Record<string, any> };

export class EntError extends Error {}

export function defaultEntitlements(): Entitlements {
  return {
    v: 1,
    limits: Object.fromEntries(LIMIT_KEYS.map((k) => [k, null])) as Entitlements["limits"],
    features: Object.fromEntries(FEATURE_KEYS.map((k) => [k, true])) as Entitlements["features"],
    policy: { min_app_version: null, offline_grace_days: null, expiry_grace_days: 0 },
  };
}

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

function intIn(v: unknown, name: string, max: number, nullable: boolean): number | null {
  if (v === null && nullable) return null;
  if (typeof v !== "number" || !Number.isInteger(v) || v < 0 || v > max) throw new EntError(`${name} must be an integer 0..${max}${nullable ? " or null (unlimited)" : ""}`);
  return v;
}

/** Strict validation of a partial entitlements object (unknown keys rejected). */
export function validatePatch(input: unknown): EntitlementsPatch {
  if (!isObj(input)) throw new EntError("entitlements must be an object");
  const out: EntitlementsPatch = {};
  for (const k of Object.keys(input)) {
    if (!["v", "limits", "features", "policy"].includes(k)) throw new EntError(`Unknown entitlements key: ${k}`);
  }
  if (input.v !== undefined && input.v !== 1) throw new EntError("entitlements.v must be 1");
  if (input.limits !== undefined) {
    if (!isObj(input.limits)) throw new EntError("limits must be an object");
    out.limits = {};
    for (const [k, v] of Object.entries(input.limits)) {
      if (!(LIMIT_KEYS as readonly string[]).includes(k)) throw new EntError(`Unknown limit: ${k}`);
      out.limits[k] = intIn(v, `limits.${k}`, MAX_LIMIT, true);
    }
  }
  if (input.features !== undefined) {
    if (!isObj(input.features)) throw new EntError("features must be an object");
    out.features = {};
    for (const [k, v] of Object.entries(input.features)) {
      if (!(FEATURE_KEYS as readonly string[]).includes(k)) throw new EntError(`Unknown feature: ${k}`);
      if (typeof v !== "boolean") throw new EntError(`features.${k} must be true or false`);
      out.features[k] = v;
    }
  }
  if (input.policy !== undefined) {
    if (!isObj(input.policy)) throw new EntError("policy must be an object");
    out.policy = {};
    for (const [k, v] of Object.entries(input.policy)) {
      if (k === "min_app_version") {
        if (v !== null && (typeof v !== "string" || !VERSION_RE.test(v))) throw new EntError("policy.min_app_version must be a version like 1.2.3 or null");
        out.policy[k] = v;
      } else if (k === "offline_grace_days") out.policy[k] = intIn(v, "policy.offline_grace_days", 365, true);
      else if (k === "expiry_grace_days") out.policy[k] = intIn(v, "policy.expiry_grace_days", 3650, false);
      else throw new EntError(`Unknown policy key: ${k}`);
    }
  }
  return out;
}

/** base (already complete) + validated patch -> complete entitlements. */
export function applyPatch(base: Entitlements, patch: EntitlementsPatch): Entitlements {
  return {
    v: 1,
    limits: { ...base.limits, ...(patch.limits as any) },
    features: { ...base.features, ...(patch.features as any) },
    policy: { ...base.policy, ...(patch.policy as any) },
  };
}

/** Full, validated entitlements (missing parts default to unlimited/true). Used for input from admins. */
export function fullFrom(input: unknown): Entitlements {
  return applyPatch(defaultEntitlements(), validatePatch(input));
}

/** Tolerant reader for stored JSON: never throws, invalid parts fall back to defaults, values are clamped. */
export function parseStored(json: string | null | undefined): Entitlements {
  const d = defaultEntitlements();
  if (!json) return d;
  try {
    const o = JSON.parse(json);
    if (!isObj(o)) return d;
    for (const k of LIMIT_KEYS) {
      const v = isObj(o.limits) ? o.limits[k] : undefined;
      if (v === null) d.limits[k] = null;
      else if (typeof v === "number" && Number.isFinite(v)) d.limits[k] = Math.min(MAX_LIMIT, Math.max(0, Math.floor(v)));
    }
    for (const k of FEATURE_KEYS) {
      const v = isObj(o.features) ? o.features[k] : undefined;
      if (typeof v === "boolean") d.features[k] = v;
    }
    const p = isObj(o.policy) ? o.policy : {};
    if (typeof p.min_app_version === "string" && VERSION_RE.test(p.min_app_version)) d.policy.min_app_version = p.min_app_version;
    if (typeof p.offline_grace_days === "number" && Number.isFinite(p.offline_grace_days)) d.policy.offline_grace_days = Math.min(365, Math.max(0, Math.floor(p.offline_grace_days)));
    if (typeof p.expiry_grace_days === "number" && Number.isFinite(p.expiry_grace_days)) d.policy.expiry_grace_days = Math.min(3650, Math.max(0, Math.floor(p.expiry_grace_days)));
    return d;
  } catch {
    return d;
  }
}

/** Human summary of limits for e-mails / dashboard. */
export function summarize(e: Entitlements): string[] {
  const lim = (v: number | null) => (v === null ? "unlimited" : String(v));
  const L = e.limits;
  const lines = [
    `Leads per day: ${lim(L.leads_per_day)}`,
    `Leads per month: ${lim(L.leads_per_month)}`,
    `Searches per day: ${lim(L.searches_per_day)}`,
    `Messages per day (WhatsApp + email): ${lim(L.messages_per_day)}`,
    `WhatsApp accounts: ${lim(L.whatsapp_accounts)}`,
    `Email accounts: ${lim(L.email_accounts)}`,
    `Projects: ${lim(L.projects)}`,
  ];
  const off = FEATURE_KEYS.filter((k) => !e.features[k]);
  if (off.length) lines.push(`Not included: ${off.join(", ")}`);
  return lines;
}
