// Builds test/fixtures/contract_vectors.json (consumed by the Worker tests AND the Python client tests).
// Reads the token vector from ../docs/LICENSE_API.md so the fixture cannot drift from the contract.
import { readFileSync, writeFileSync } from "node:fs";
import { createPrivateKey, sign } from "node:crypto";

// entitlements token vector (docs/ENTITLEMENTS.md): signed here with node:crypto, checked by the Worker AND the Python reference
const canon = (v) => Array.isArray(v) ? "[" + v.map(canon).join(",") + "]" : v && typeof v === "object" ? "{" + Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + canon(v[k])).join(",") + "}" : JSON.stringify(v);
const entPayload = {
  v: 1, license_id: "lic_1", plan: "custom", plan_name: "Trial",
  ent: {
    v: 1,
    limits: { leads_per_day: 25, leads_per_month: null, searches_per_day: null, messages_per_day: 0, whatsapp_accounts: null, email_accounts: null, projects: null },
    features: { schedules: true, rotation: true, enrichment: true, import: true, export: false, google_signin: true, live_announcements: true, campaigns: true },
    policy: { min_app_version: "1.2.0", offline_grace_days: 3, expiry_grace_days: 0 },
  },
  machine_hash: "a".repeat(64), parts: { guid: "b".repeat(64) }, issued_at: 1700000000, token_expires_at: 1700259200,
  license_expires_at: 1700259200, features: ["core"], engine_key: Buffer.alloc(32, 9).toString("base64"), offline_grace_days: 3,
};
const pkcs8 = Buffer.concat([Buffer.from("302e020100300506032b657004220420", "hex"), Buffer.alloc(32, 7)]);
const entBody = Buffer.from(canon(entPayload)).toString("base64url");
const entToken = `LGT1.${entBody}.` + sign(null, Buffer.from(`LGT1.${entBody}`), createPrivateKey({ key: pkcs8, format: "der", type: "pkcs8" })).toString("base64url");

const doc = readFileSync(new URL("../../docs/LICENSE_API.md", import.meta.url), "utf8");
const token = doc.match(/^(LGT1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)$/m)?.[1];
if (!token) throw new Error("token vector not found in LICENSE_API.md");
const out = {
  note: "Test-only secrets. Generated from docs/LICENSE_API.md by scripts/make-fixture.mjs.",
  key_vector: {
    hmac_secret_bytes_hex: Array.from({ length: 32 }, (_, i) => i.toString(16).padStart(2, "0")).join(""),
    key: "LGEN-0123-4567-89AB-CDEF-SHS4",
    key_hash: "b437257b41c56dfc38e68a16a06c7b48d9b943468c1c4c499cab900004ac6b2b",
  },
  token_vector: {
    seed_b64: Buffer.alloc(32, 7).toString("base64"),
    public_key_b64: "6kpsY+KcUgq+9VB7Ey7F+ZVHdq6+vnuSQh7qaRRG0iw=",
    payload: {
      v: 1, license_id: "lic_1", plan: "week", machine_hash: "a".repeat(64),
      parts: { guid: "b".repeat(64) }, issued_at: 1700000000, token_expires_at: 1700604800,
      license_expires_at: null, features: ["core"], engine_key: Buffer.alloc(32, 9).toString("base64"),
      offline_grace_days: 7,
    },
    token,
  },
  entitlements_token_vector: { seed_b64: Buffer.alloc(32, 7).toString("base64"), payload: entPayload, token: entToken },
};
writeFileSync(new URL("../test/fixtures/contract_vectors.json", import.meta.url), JSON.stringify(out, null, 2) + "\n");
console.log("wrote test/fixtures/contract_vectors.json");
