import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { exports } from "cloudflare:workers";
import { defaultEntitlements, parseStored } from "../src/entitlements";
import { b64uDecode } from "../src/util";
import { E, activate, admin, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const T0 = 1_800_000_000;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const payloadOf = (token: string) => JSON.parse(new TextDecoder().decode(b64uDecode(token.split(".")[1])));

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.ADMIN_RATE_PER_MIN = "1000";
  E.FAIL_LOCK_PER_HOUR = "1000";
  E.LIVE_CONNECT_PER_MIN = "1000";
});
afterEach(realTime);

const planBody = (over: Record<string, unknown> = {}) => ({
  name: "Test plan",
  term_seconds: 30 * 86400,
  entitlements: { limits: { leads_per_day: 10, messages_per_day: 0 }, features: { export: false }, policy: { offline_grace_days: 3 } },
  ...over,
});

describe("entitlements in token and responses", () => {
  it("legacy keys (generated without a plan) carry unlimited/true entitlements in token and response", async () => {
    setTime(T0);
    const { key } = await makeKey("lifetime");
    const a = await activate(key);
    expect(a.status).toBe(200);
    const ent = a.body.license.entitlements;
    expect(ent).toEqual(defaultEntitlements());
    expect(Object.values(ent.limits).every((v) => v === null)).toBe(true);
    expect(Object.values(ent.features).every((v) => v === true)).toBe(true);
    expect(payloadOf(a.body.token).ent).toEqual(ent);
    expect(a.body.license.plan_name).toBeNull();
    expect(a.body.release).toBeNull();
    const v = await validate(a.body.token);
    expect(v.body.license.entitlements).toEqual(ent);
  });

  it("migration backfilled pre-existing rows (NULL entitlements still read as unlimited)", async () => {
    setTime(T0);
    const { key, id } = await makeKey("year");
    await E.DB.prepare("UPDATE licenses SET entitlements_json = NULL WHERE id = ?1").bind(id).run();
    const a = await activate(key);
    expect(a.body.license.entitlements).toEqual(defaultEntitlements());
  });

  it("stored values are clamped/sanitised when read", () => {
    const e = parseStored(JSON.stringify({ limits: { leads_per_day: -5, projects: 9e12, messages_per_day: "x" }, features: { export: "no" }, policy: { offline_grace_days: 9999, min_app_version: "bad" } }));
    expect(e.limits.leads_per_day).toBe(0);
    expect(e.limits.projects).toBe(1_000_000_000);
    expect(e.limits.messages_per_day).toBeNull();
    expect(e.features.export).toBe(true);
    expect(e.policy.offline_grace_days).toBe(365);
    expect(e.policy.min_app_version).toBeNull();
  });

  it("policy.offline_grace_days shortens the signed token lifetime", async () => {
    setTime(T0);
    const p = await admin("POST", "/plans", planBody());
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    const a = await activate(g.body.keys[0].key);
    const pl = payloadOf(a.body.token);
    expect(pl.token_expires_at).toBe(T0 + 3 * 86400);
    expect(pl.offline_grace_days).toBe(3);
  });
});

describe("plans", () => {
  it("seeds default plans; create / edit / duplicate / archive; validation", async () => {
    const list = await admin("GET", "/plans");
    expect(list.body.plans.map((p: any) => p.name)).toEqual(expect.arrayContaining(["Trial", "Starter", "Pro", "Unlimited"]));
    expect(list.body.plans.find((p: any) => p.name === "Unlimited").term_seconds).toBeNull();
    expect(list.body.plans.find((p: any) => p.name === "Trial").term_seconds).toBe(3 * 86400);

    const c = await admin("POST", "/plans", planBody());
    expect(c.status).toBe(201);
    const id = c.body.id;
    const got = await admin("GET", `/plans/${id}`);
    expect(got.body.plan.entitlements.limits.leads_per_day).toBe(10);
    expect(got.body.plan.entitlements.limits.projects).toBeNull();

    expect((await admin("PUT", `/plans/${id}`, { name: "Renamed", entitlements: { limits: { leads_per_day: null } } })).status).toBe(200);
    expect((await admin("GET", `/plans/${id}`)).body.plan.name).toBe("Renamed");

    const d = await admin("POST", `/plans/${id}/duplicate`, {});
    expect(d.status).toBe(201);
    expect((await admin("GET", `/plans/${d.body.id}`)).body.plan.name).toBe("Renamed (copy)");

    expect((await admin("DELETE", `/plans/${id}`)).body.archived).toBe(true);
    expect((await admin("GET", "/plans")).body.plans.find((p: any) => p.id === id)).toBeUndefined();
    expect((await admin("GET", "/plans?include_archived=1")).body.plans.find((p: any) => p.id === id).active).toBe(false);

    // validation: unknown key, non-integer, negative, too large, bad term
    expect((await admin("POST", "/plans", planBody({ entitlements: { limits: { bogus: 1 } } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ entitlements: { limits: { projects: 1.5 } } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ entitlements: { limits: { projects: -1 } } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ entitlements: { limits: { projects: 2e9 } } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ entitlements: { features: { export: "yes" } } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ entitlements: { nope: {} } }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ term_seconds: 5 }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ name: "" }))).status).toBe(400);
    expect((await admin("POST", "/plans", planBody({ term_seconds: undefined, lifetime: true }))).status).toBe(201);
  });

  it("accepts, returns and updates price_display; rejects values over 80 chars", async () => {
    const seeded = await admin("GET", "/plans");
    expect(seeded.body.plans.find((p: any) => p.name === "Trial").price_display).toBeNull();

    const c = await admin("POST", "/plans", planBody({ price_display: "₹999 / $12" }));
    expect(c.status).toBe(201);
    const id = c.body.id;
    expect((await admin("GET", `/plans/${id}`)).body.plan.price_display).toBe("₹999 / $12");
    expect((await admin("GET", "/plans")).body.plans.find((p: any) => p.id === id).price_display).toBe("₹999 / $12");

    expect((await admin("PUT", `/plans/${id}`, { price_display: "₹1499 / $18" })).status).toBe(200);
    expect((await admin("GET", `/plans/${id}`)).body.plan.price_display).toBe("₹1499 / $18");

    // clearing it back to unset
    expect((await admin("PUT", `/plans/${id}`, { price_display: null })).status).toBe(200);
    expect((await admin("GET", `/plans/${id}`)).body.plan.price_display).toBeNull();

    // omitting price_display on update leaves the stored value untouched
    await admin("PUT", `/plans/${id}`, { price_display: "₹999 / $12" });
    expect((await admin("PUT", `/plans/${id}`, { name: "Renamed price plan" })).status).toBe(200);
    expect((await admin("GET", `/plans/${id}`)).body.plan.price_display).toBe("₹999 / $12");

    expect((await admin("POST", "/plans", planBody({ price_display: "x".repeat(81) }))).status).toBe(400);
    expect((await admin("PUT", `/plans/${id}`, { price_display: "x".repeat(81) })).status).toBe(400);
  });
});

describe("generate by plan", () => {
  it("applies plan term + entitlements, per-key overrides, quantity, customer", async () => {
    setTime(T0);
    const p = await admin("POST", "/plans", planBody());
    const g = await admin("POST", "/licenses/generate", {
      plan_id: p.body.id,
      quantity: 2,
      customer_name: "Ann",
      customer_email: "ann@example.com",
      entitlements: { limits: { projects: 7 } },
      transfers: 2,
      note: "hi",
    });
    expect(g.status).toBe(201);
    expect(g.body.keys).toHaveLength(2);
    const a = await activate(g.body.keys[0].key);
    const ent = a.body.license.entitlements;
    expect(ent.limits).toMatchObject({ leads_per_day: 10, messages_per_day: 0, projects: 7, leads_per_month: null });
    expect(ent.features.export).toBe(false);
    expect(a.body.license.plan_name).toBe("Test plan");
    expect(a.body.license.expires_at).toBe(T0 + 30 * 86400);
    expect(a.body.license.transfers_remaining).toBe(2);
    expect(payloadOf(a.body.token).ent).toEqual(ent);
    const det = await admin("GET", `/licenses/${g.body.keys[0].id}`);
    expect(det.body.license.customer_email).toBe("ann@example.com");
    expect(det.body.license.plan_name).toBe("Test plan");
    expect(det.body.license.entitlements.limits.projects).toBe(7);

    // term override, lifetime override
    const g2 = await admin("POST", "/licenses/generate", { plan_id: p.body.id, term_seconds: 7200 });
    expect((await activate(g2.body.keys[0].key, machine("b"))).body.license.expires_at).toBe(T0 + 7200);
    const g3 = await admin("POST", "/licenses/generate", { plan_id: p.body.id, lifetime: true });
    const a3 = await activate(g3.body.keys[0].key, machine("c"));
    expect(a3.body.license.plan).toBe("lifetime");
    expect(a3.body.license.expires_at).toBeNull();

    expect((await admin("POST", "/licenses/generate", { plan_id: "plan_missing" })).status).toBe(404);
    expect((await admin("POST", "/licenses/generate", { plan_id: p.body.id, entitlements: { limits: { x: 1 } } })).status).toBe(400);
    await admin("DELETE", `/plans/${p.body.id}`);
    expect((await admin("POST", "/licenses/generate", { plan_id: p.body.id })).status).toBe(400);
  });
});

describe("entitlement edits", () => {
  it("PATCH changes the next validate, audit-logged, refresh pushed to the live socket", async () => {
    const p = await admin("POST", "/plans", planBody());
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    const m = machine();
    const a = await activate(g.body.keys[0].key, m);
    const id = g.body.keys[0].id;

    const res: Response = await (exports as any).default.fetch(new Request("https://lic.test/v1/live", { headers: { upgrade: "websocket", authorization: "Bearer " + a.body.token, "cf-connecting-ip": "203.0.113.9" } }));
    expect(res.status).toBe(101);
    const ws = (res as any).webSocket as WebSocket;
    ws.accept();
    const msgs: any[] = [];
    ws.addEventListener("message", (e) => {
      try {
        msgs.push(JSON.parse(String(e.data)));
      } catch {}
    });
    await sleep(100);

    const r = await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { limits: { leads_per_day: 999, projects: null }, features: { export: true }, policy: { min_app_version: "1.0.0" } } });
    expect(r.status).toBe(200);
    expect(r.body.pushed).toBe(1);
    const end = Date.now() + 2000;
    while (Date.now() < end && !msgs.some((x) => x.type === "refresh")) await sleep(20);
    expect(msgs.some((x) => x.type === "refresh")).toBe(true);
    // the socket stays open (unlike revoke)
    expect(msgs.some((x) => x.type === "closed")).toBe(false);

    const v = await validate(a.body.token, m);
    expect(v.body.license.entitlements.limits.leads_per_day).toBe(999);
    expect(v.body.license.entitlements.limits.messages_per_day).toBe(0); // untouched by the merge
    expect(v.body.license.entitlements.features.export).toBe(true);
    expect(v.body.license.entitlements.policy.min_app_version).toBe("1.0.0");

    const aud = await admin("GET", "/audit");
    expect(aud.body.entries.some((e: any) => e.action === "set_entitlements" && e.target === id)).toBe(true);

    // replace mode resets everything else to unlimited
    await admin("PATCH", `/licenses/${id}/entitlements`, { mode: "replace", entitlements: { limits: { projects: 1 } } });
    const v2 = await validate(a.body.token, m);
    expect(v2.body.license.entitlements.limits).toMatchObject({ projects: 1, leads_per_day: null, messages_per_day: null });
    ws.close();
  });

  it("validation, unknown keys rejected, also_extend_term", async () => {
    setTime(T0);
    const p = await admin("POST", "/plans", planBody());
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    const id = g.body.keys[0].id;
    await activate(g.body.keys[0].key);
    expect((await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { limits: { nope: 1 } } })).status).toBe(400);
    expect((await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { limits: { projects: "3" } } })).status).toBe(400);
    expect((await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { limits: { projects: 1e10 } } })).status).toBe(400);
    expect((await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { policy: { min_app_version: "x" } } })).status).toBe(400);
    expect((await admin("PATCH", `/licenses/${id}/entitlements`, {})).status).toBe(400);
    expect((await admin("PATCH", "/licenses/lic_000000000000/entitlements", { entitlements: {} })).status).toBe(404);
    const r = await admin("PATCH", `/licenses/${id}/entitlements`, { entitlements: { limits: { projects: 5 } }, also_extend_term: 10 });
    expect(r.status).toBe(200);
    expect((await admin("GET", `/licenses/${id}`)).body.license.expires_at).toBe(T0 + 40 * 86400);
  });

  it("bulk edit by ids/filter with dry_run, and apply-plan-to-all-keys", async () => {
    const p = await admin("POST", "/plans", planBody());
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id, count: 3 });
    const ids = g.body.keys.map((k: any) => k.id);
    const other = await makeKey("week");

    const dry = await admin("POST", "/licenses/bulk-entitlements", { ids, entitlements: { limits: { projects: 4 } }, dry_run: true });
    expect(dry.body).toEqual({ dry_run: true, would_update: 3 });
    expect((await admin("GET", `/licenses/${ids[0]}`)).body.license.entitlements.limits.projects).toBeNull();
    expect((await admin("POST", "/licenses/bulk-entitlements", { ids, entitlements: { limits: { projects: 4 } } })).status).toBe(400); // confirm missing
    const go = await admin("POST", "/licenses/bulk-entitlements", { filter: { plan_id: p.body.id }, entitlements: { limits: { projects: 4 } }, confirm: true });
    expect(go.body.updated).toBe(3);
    for (const id of ids) expect((await admin("GET", `/licenses/${id}`)).body.license.entitlements.limits.projects).toBe(4);
    expect((await admin("GET", `/licenses/${other.id}`)).body.license.entitlements.limits.projects).toBeNull();
    expect((await admin("POST", "/licenses/bulk-entitlements", { filter: {}, entitlements: {}, dry_run: true })).status).toBe(400);
    expect((await admin("POST", "/licenses/bulk-entitlements", { ids, entitlements: { bad: 1 }, dry_run: true })).status).toBe(400);

    // edit the plan, existing keys unchanged until applied
    await admin("PUT", `/plans/${p.body.id}`, { entitlements: { limits: { projects: 9 } } });
    expect((await admin("GET", `/licenses/${ids[0]}`)).body.license.entitlements.limits.projects).toBe(4);
    expect((await admin("POST", `/plans/${p.body.id}/apply`, { dry_run: true })).body.would_update).toBe(3);
    expect((await admin("POST", `/plans/${p.body.id}/apply`, {})).status).toBe(400);
    expect((await admin("POST", `/plans/${p.body.id}/apply`, { confirm: true })).body.updated).toBe(3);
    expect((await admin("GET", `/licenses/${ids[1]}`)).body.license.entitlements.limits).toMatchObject({ projects: 9, leads_per_day: null });
  });

  it("editing a plan alone does not push a live refresh, but Apply to keys pushes one to every connected key (owner-reported bug repro)", async () => {
    // Reproduces the "set leads/day to 5 in the dashboard and the app kept going" report: editing the PLAN
    // must be a silent no-op for already-activated keys (no live push, entitlements unchanged) until the admin
    // explicitly applies it - at which point every affected, connected key must get an instant refresh.
    const p = await admin("POST", "/plans", planBody({ entitlements: { limits: { leads_per_day: null } } }));
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    const id = g.body.keys[0].id;
    const m = machine();
    const a = await activate(g.body.keys[0].key, m);

    const res: Response = await (exports as any).default.fetch(new Request("https://lic.test/v1/live", { headers: { upgrade: "websocket", authorization: "Bearer " + a.body.token, "cf-connecting-ip": "203.0.113.10" } }));
    expect(res.status).toBe(101);
    const ws = (res as any).webSocket as WebSocket;
    ws.accept();
    const msgs: any[] = [];
    ws.addEventListener("message", (e) => { try { msgs.push(JSON.parse(String(e.data))); } catch {} });
    await sleep(100);

    // 1) Editing the plan's limit to 5 (what the owner did) must NOT touch the already-issued key or push anything.
    const put = await admin("PUT", `/plans/${p.body.id}`, { entitlements: { limits: { leads_per_day: 5 } } });
    expect(put.body.note).toMatch(/Apply to keys/);
    await sleep(150);
    expect(msgs.some((x) => x.type === "refresh")).toBe(false);
    let v = await validate(a.body.token, m);
    expect(v.body.license.entitlements.limits.leads_per_day).toBeNull(); // still unlimited: the scraper would keep going past 5

    // 2) Apply to keys (the fix: the dashboard now prompts for this immediately after Save) must update the
    //    key AND push an instant refresh, exactly like a direct per-key PATCH already does.
    const dry = await admin("POST", `/plans/${p.body.id}/apply`, { dry_run: true });
    expect(dry.body.would_update).toBe(1);
    const applied = await admin("POST", `/plans/${p.body.id}/apply`, { confirm: true });
    expect(applied.body.updated).toBe(1);
    const end = Date.now() + 2000;
    while (Date.now() < end && !msgs.some((x) => x.type === "refresh")) await sleep(20);
    expect(msgs.some((x) => x.type === "refresh")).toBe(true);

    v = await validate(a.body.token, m);
    expect(v.body.license.entitlements.limits.leads_per_day).toBe(5); // now actually enforced
    ws.close();
  });
});

describe("enforced updates", () => {
  it("release carries enforce_after; new activations below min_supported are refused with update_required", async () => {
    setTime(T0);
    await admin("PUT", "/releases", { latest_version: "2.0.0", min_supported: "1.5.0", mandatory: true, enforce_after: T0 + 86400, download_url: "https://example.com/dl" });
    const { key } = await makeKey("year");
    const old = await activate(key, machine(), { app_version: "1.4.0" });
    expect(old.status).toBe(426);
    expect(old.body.error.code).toBe("update_required");
    const ok = await activate(key, machine(), { app_version: "1.6.0" });
    expect(ok.status).toBe(200);
    expect(ok.body.release).toMatchObject({ latest_version: "2.0.0", min_supported: "1.5.0", mandatory: true, enforce_after: T0 + 86400 });
    // validate is never refused: the app must learn about the update
    const v = await validate(ok.body.token, machine(), { app_version: "1.4.0" });
    expect(v.status).toBe(200);
    expect(v.body.release.mandatory).toBe(true);
    expect((await admin("PUT", "/releases", { latest_version: "2.0.0", enforce_after: "soon" })).status).toBe(400);
  });

  it("policy.min_app_version refuses new activations from older apps", async () => {
    const p = await admin("POST", "/plans", planBody({ entitlements: { policy: { min_app_version: "3.0.0" } } }));
    const g = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    expect((await activate(g.body.keys[0].key, machine(), { app_version: "2.9.9" })).body.error.code).toBe("update_required");
    expect((await activate(g.body.keys[0].key, machine(), { app_version: "3.0.0" })).status).toBe(200);
    // no version sent: not refused
    const g2 = await admin("POST", "/licenses/generate", { plan_id: p.body.id });
    expect((await post("/v1/activate", { key: g2.body.keys[0].key, machine: machine("d") })).status).toBe(200);
  });
});

describe("contract vector", () => {
  it("the Worker signs the entitlements token vector byte for byte", async () => {
    const v = (await import("./fixtures/contract_vectors.json")).default.entitlements_token_vector;
    const { signToken, verifyToken } = await import("../src/tokens");
    expect(await signToken(v.seed_b64, v.payload as any)).toBe(v.token);
    expect((await verifyToken(v.seed_b64, v.token))!.ent).toEqual(v.payload.ent);
  });
});
