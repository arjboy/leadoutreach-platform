// Builds test/fixtures/contract_vectors.json (consumed by the Worker tests AND the Python client tests).
// Reads the token vector from ../docs/LICENSE_API.md so the fixture cannot drift from the contract.
import { readFileSync, writeFileSync } from "node:fs";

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
};
writeFileSync(new URL("../test/fixtures/contract_vectors.json", import.meta.url), JSON.stringify(out, null, 2) + "\n");
console.log("wrote test/fixtures/contract_vectors.json");
