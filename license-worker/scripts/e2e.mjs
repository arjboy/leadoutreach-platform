// End-to-end test against a LOCAL `wrangler dev` (no network, no Cloudflare account):
// generates keys through the admin API, verifies the token with node:crypto and the public key,
// then drives the REAL Python client (leadgen/licensing) if present (else only the Node client runs).
import { spawn, spawnSync } from "node:child_process";
import { createHmac, createPublicKey, verify } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";

const PORT = 8798;
const URL_ = `http://127.0.0.1:${PORT}`;
const STATE = ".e2e-tmp/state";
const PY = "C:/Users/arjbo/LeadGen/venv/Scripts/python.exe";
const win = process.platform === "win32";
if (!existsSync(".dev.vars")) spawnSync("node", ["scripts/keygen.mjs", "--dev"], { stdio: "ignore" });
const vars = Object.fromEntries(
  readFileSync(".dev.vars", "utf8").split("\n").filter(Boolean).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1)]),
);
const PUB = spawnSync("node", ["scripts/keygen.mjs", "--public"], { encoding: "utf8" }).stdout.trim();
rmSync(STATE, { recursive: true, force: true });
mkdirSync(".e2e-tmp", { recursive: true });

const npx = win ? "npx.cmd" : "npx";
const mig = spawnSync(npx, ["wrangler", "d1", "migrations", "apply", "leadgen-license", "--local", "--persist-to", STATE], { encoding: "utf8", shell: win });
if (mig.status !== 0) { console.error(mig.stdout, mig.stderr); process.exit(1); }
const dev = spawn(npx, ["wrangler", "dev", "--port", String(PORT), "--persist-to", STATE, "--var", "WEBHOOK_SECRET:e2e-webhook-secret"], { shell: win, stdio: ["ignore", "pipe", "pipe"] });
const stop = () => { try { if (win) spawnSync("taskkill", ["/pid", String(dev.pid), "/T", "/F"]); else dev.kill(); } catch {} };
process.on("exit", stop);
const assert = (c, m) => { if (!c) { console.error("FAIL:", m); stop(); process.exit(1); } console.log("ok -", m); };

let up = false;
for (let i = 0; i < 60 && !up; i++) {
  try { up = (await fetch(URL_ + "/healthz")).ok; } catch {}
  if (!up) await new Promise((r) => setTimeout(r, 1000));
}
assert(up, "wrangler dev is up");

const adm = async (method, path, body) => {
  const r = await fetch(URL_ + "/admin/api" + path, { method, headers: { authorization: "Bearer " + vars.ADMIN_TOKEN, "content-type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
};
const sha = async (s) => Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s))).toString("hex");
const machine = async (n) => {
  const parts = {};
  for (const k of ["guid", "cpu", "disk", "board"]) parts[k] = await sha(`${k}-${n}`);
  return { id_hash: await sha("id" + n), parts };
};

const gen = await adm("POST", "/licenses/generate", { count: 3, plan: "week", note: "e2e" });
assert(gen.status === 201 && gen.body.keys.length === 3, "admin generated 3 week keys");
const [k1, k2] = gen.body.keys.map((k) => k.key);

const post = (body) => fetch(URL_ + "/v1/activate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
const act = await post({ key: k1, machine: await machine(9), app_version: "1.0.0", stats_opt_in: false });
const ab = await act.json();
assert(act.status === 200, "node client activated");
const [pre, body, sig] = ab.token.split(".");
const spki = Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), Buffer.from(PUB, "base64")]);
const good = verify(null, Buffer.from(`${pre}.${body}`), createPublicKey({ key: spki, format: "der", type: "spki" }), Buffer.from(sig, "base64url"));
assert(good, "token signature verifies with node:crypto + embedded public key");
const payload = JSON.parse(Buffer.from(body, "base64url"));
assert(payload.license_expires_at - payload.issued_at === 7 * 86400, "week term computed from first activation");
const second = await post({ key: k1, machine: await machine(10), app_version: "1.0.0" });
assert(second.status === 403 && (await second.json()).error.code === "key_already_used", "second machine refused (node)");

// --- live push: the node client opens /v1/live with its token, the admin publishes, the socket receives it
const liveMsgs = [];
const sock = new WebSocket(`ws://127.0.0.1:${PORT}/v1/live`, { headers: { authorization: "Bearer " + ab.token } });
sock.onmessage = (e) => { try { liveMsgs.push(JSON.parse(String(e.data))); } catch {} };
const until = async (pred, ms = 8000) => { const end = Date.now() + ms; while (Date.now() < end) { const m = liveMsgs.find(pred); if (m) return m; await new Promise((r) => setTimeout(r, 50)); } return null; };
assert(await until((m) => m.type === "hello"), "live socket accepted with the license token");
const t0 = Date.now();
const pub = await adm("POST", "/announcements", { title: "e2e live", body: "pushed", level: "info" });
const got = await until((m) => m.type === "announcement" && m.id === pub.body.id);
assert(got && got.title === "e2e live", `announcement pushed to the open socket in ${Date.now() - t0} ms`);
await adm("DELETE", "/announcements/" + pub.body.id);
assert(await until((m) => m.type === "refresh"), "delete sends a refresh hint");
sock.close();
const st = await adm("PUT", "/settings", { check_interval_seconds: 60 });
assert(st.body.check_interval_seconds === 300, "check interval is clamped to 300 s");
await adm("PUT", "/settings", { check_interval_seconds: 3600 });
const refused = await new Promise((res) => { const w = new WebSocket(`ws://127.0.0.1:${PORT}/v1/live`); w.onopen = () => res(false); w.onerror = () => res(true); setTimeout(() => res(false), 5000); });
assert(refused, "/v1/live without a token is refused")

// --- entitlements, plans, store orders, enforced updates
const plan = await adm("POST", "/plans", { name: "E2E Plan", term_seconds: 30 * 86400, entitlements: { limits: { leads_per_day: 12, messages_per_day: 0 }, features: { export: false } } });
assert(plan.status === 201, "plan created");
await adm("PUT", "/skus", { sku: "E2E-SKU", plan_id: plan.body.id, quantity_per_unit: 1 });
const rawOrder = JSON.stringify({ order_id: "E2E-" + Date.now(), customer: { name: "E2E", email: "e2e@example.com" }, items: [{ sku: "E2E-SKU", quantity: 1 }] });
const hook = (raw, sigSecret) => fetch(URL_ + "/v1/integrations/order", { method: "POST", headers: { "content-type": "application/json", "x-timestamp": String(Math.floor(Date.now() / 1000)), "x-signature": createHmac("sha256", sigSecret).update(raw).digest("hex") }, body: raw });
assert((await hook(rawOrder, "wrong-secret")).status === 401, "order webhook with a bad signature is refused");
const okHook = await hook(rawOrder, "e2e-webhook-secret");
assert(okHook.status === 200 && (await okHook.json()).results[0].keys_issued === 1, "signed order webhook issues a key");
assert((await (await hook(rawOrder, "e2e-webhook-secret")).json()).results[0].result === "duplicate", "webhook retry is idempotent");
const ords = await adm("GET", "/orders");
const ord = ords.body.orders[0];
const rev = await adm("POST", `/orders/${ord.id}/reveal`, {});
const orderKey = /LOUT(?:-[0-9A-Z]{4}){5}/.exec(rev.body.email.body)[0];
const oa = await (await post({ key: orderKey, machine: await machine(21), app_version: "1.0.0" })).json();
assert(oa.license.entitlements.limits.leads_per_day === 12 && oa.license.entitlements.features.export === false && oa.license.plan_name === "E2E Plan", "order key activates with the plan's entitlements");
const tokEnt = JSON.parse(Buffer.from(oa.token.split(".")[1], "base64url")).ent;
assert(isDeepStrictEqual(tokEnt, oa.license.entitlements), "signed token carries the same entitlements");
const licId = (await adm("GET", `/orders/${ord.id}`)).body.licenses[0].id;
assert((await adm("PATCH", `/licenses/${licId}/entitlements`, { entitlements: { limits: { leads_per_day: 77 } } })).status === 200, "entitlement edit accepted");
const vv = await (await fetch(URL_ + "/v1/validate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: oa.token, machine: await machine(21), app_version: "1.0.0" }) })).json();
assert(vv.license.entitlements.limits.leads_per_day === 77, "edited entitlements appear at the next validate");
await adm("PUT", "/releases", { latest_version: "9.0.0", min_supported: "8.0.0", mandatory: true, enforce_after: Math.floor(Date.now() / 1000) + 86400 });
const oldAct = await post({ key: k2 ?? gen.body.keys[2].key, machine: await machine(22), app_version: "1.0.0" });
assert(oldAct.status === 426 && (await oldAct.json()).error.code === "update_required", "new activation from an old app -> update_required");
const rel = await (await fetch(URL_ + "/v1/validate", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token: oa.token, machine: await machine(21), app_version: "1.0.0" }) })).json();
assert(rel.release.enforce_after > 0 && rel.release.mandatory === true, "validate returns enforce_after + mandatory");
await adm("PUT", "/releases", { latest_version: "1.0.0" });
const dis = await fetch(URL_ + "/v1/integrations/stripe", { method: "POST", body: "{}" });
assert(dis.status === 404, "provider without its secret answers 404");

let which = "node client only";
if (existsSync(PY) && existsSync("../leadgen/licensing/client.py")) {
  const r = spawnSync(PY, ["scripts/e2e_client.py"], {
    encoding: "utf8",
    env: { ...process.env, E2E_URL: URL_, E2E_PUB: PUB, E2E_ADMIN: vars.ADMIN_TOKEN, E2E_KEY: k2, E2E_TMP: ".e2e-tmp/client", PYTHONIOENCODING: "utf-8" },
  });
  console.log(r.stdout, r.stderr.split("\n").slice(-8).join("\n"));
  assert(r.status === 0 && r.stdout.includes("E2E-PY-OK"), "REAL python client: activate, announcement, update notice, fuzzy drift, second machine, revoke");
  which = "real python client + node";
} else console.log("NOTE: python client not found; only the node client ran");
console.log(`\nE2E PASSED (${which})`);
stop();
process.exit(0);
