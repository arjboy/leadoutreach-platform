#!/usr/bin/env node
// Generates the secrets for the LeadGen license worker.
//   node scripts/keygen.mjs            -> prints everything (public key + secrets)
//   node scripts/keygen.mjs --dev      -> also writes .dev.vars for `wrangler dev` (gitignored)
//   node scripts/keygen.mjs --public   -> derive+print the public key from SIGNING_PRIVATE_KEY in env / .dev.vars
import { generateKeyPairSync, createPrivateKey, createPublicKey, randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const PKCS8_PREFIX = Buffer.from("302e020100300506032b657004220420", "hex");

function publicFromSeed(seedB64) {
  const seed = Buffer.from(seedB64, "base64");
  if (seed.length !== 32) throw new Error("seed must be 32 bytes");
  const priv = createPrivateKey({ key: Buffer.concat([PKCS8_PREFIX, seed]), format: "der", type: "pkcs8" });
  const pub = createPublicKey(priv).export({ format: "der", type: "spki" });
  return Buffer.from(pub).subarray(-32).toString("base64");
}

if (process.argv.includes("--public")) {
  let seed = process.env.SIGNING_PRIVATE_KEY;
  if (!seed && existsSync(".dev.vars")) {
    const m = readFileSync(".dev.vars", "utf8").match(/^SIGNING_PRIVATE_KEY=(.+)$/m);
    seed = m?.[1];
  }
  if (!seed) throw new Error("set SIGNING_PRIVATE_KEY or create .dev.vars");
  console.log(publicFromSeed(seed.trim()));
  process.exit(0);
}

const { privateKey } = generateKeyPairSync("ed25519");
const der = privateKey.export({ format: "der", type: "pkcs8" });
const seed = Buffer.from(der).subarray(-32).toString("base64");
const secrets = {
  SIGNING_PRIVATE_KEY: seed,
  KEY_HMAC_SECRET: randomBytes(32).toString("base64"),
  ENGINE_KEY: randomBytes(32).toString("base64"),
  ADMIN_TOKEN: randomBytes(32).toString("base64url"),
};
const pub = publicFromSeed(seed);

console.log("=== PUBLIC key (embed in the desktop client, leadgen/licensing) ===");
console.log(pub);
console.log("\n=== SECRETS (store in `wrangler secret put <NAME>`; never commit) ===");
for (const [k, v] of Object.entries(secrets)) console.log(`${k}=${v}`);

if (process.argv.includes("--dev")) {
  if (existsSync(".dev.vars") && !process.argv.includes("--force")) {
    console.error("\n.dev.vars already exists; pass --force to overwrite.");
  } else {
    writeFileSync(".dev.vars", Object.entries(secrets).map(([k, v]) => `${k}=${v}`).join("\n") + "\n");
    console.log("\nWrote .dev.vars (gitignored) for local `wrangler dev`.");
  }
}
console.log("\nKeep ENGINE_KEY and KEY_HMAC_SECRET stable: changing KEY_HMAC_SECRET invalidates every issued key.");
