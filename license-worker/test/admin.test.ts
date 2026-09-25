import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { E, activate, admin, call, hex, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const T0 = 1_800_000_000;
const DAY = 86400;

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.RESEND_API_KEY = undefined;
  E.FROM_EMAIL = "";
  E.SUPPORT_EMAIL = "support@example.test";
});
afterEach(() => {
  realTime();
  vi.restoreAllMocks();
});

const usage = (o: Record<string, unknown> = {}) => ({
  launches_since_last: 3, active_days_30: 12, leads_total: 1500, leads_added_since_last: 40,
  messages_sent_since_last: 25, messages_failed_since_last: 1, projects_count: 4,
  whatsapp_accounts: 2, email_accounts: 1, os: "Windows 11", app_version: "1.2.3", ...o,
});

describe("admin auth", () => {
  it("rejects missing, wrong and malformed tokens with 401", async () => {
    for (const h of [{}, { authorization: "Bearer nope" }, { authorization: "Basic abc" }, { authorization: "Bearer " }]) {
      const r = await call("/admin/api/stats/overview", { headers: h as any });
      expect(r.status).toBe(401);
      expect(r.body.error.code).toBe("unauthorized");
    }
    expect((await admin("GET", "/stats/overview")).status).toBe(200);
  });

  it("locks out an IP after repeated failures (and audit-logs them)", async () => {
    for (let i = 0; i < 10; i++) await call("/admin/api/licenses", { headers: { authorization: "Bearer bad" + i } });
    const r = await call("/admin/api/licenses", { headers: { authorization: "Bearer " + E.ADMIN_TOKEN } });
    expect(r.status).toBe(429);
    const n = (await E.DB.prepare("SELECT COUNT(*) AS n FROM admin_audit WHERE action='auth_failed'").first()).n;
    expect(n).toBe(10);
  });

  it("refuses cross-origin browser requests", async () => {
    const r = await admin("GET", "/config", undefined, { headers: { authorization: "Bearer " + E.ADMIN_TOKEN, origin: "https://evil.example" } });
    expect(r.status).toBe(403);
    const same = await admin("GET", "/config", undefined, { headers: { authorization: "Bearer " + E.ADMIN_TOKEN, origin: "https://lic.test" } });
    expect(same.status).toBe(200);
    expect(same.headers.get("access-control-allow-origin")).toBeNull();
  });

  it("admin API is rate limited", async () => {
    E.ADMIN_RATE_PER_MIN = "3";
    for (let i = 0; i < 3; i++) expect((await admin("GET", "/config")).status).toBe(200);
    expect((await admin("GET", "/config")).status).toBe(429);
    E.ADMIN_RATE_PER_MIN = "120";
  });

  it("never returns hashes or the full machine id", async () => {
    const { key, id } = await makeKey("year");
    await activate(key, machine("a"));
    const r = await admin("GET", `/licenses/${id}`);
    expect(r.text).not.toMatch(/key_hash|[0-9a-f]{64}/);
  });
});

describe("key generation", () => {
  it("returns raw keys once; list/detail never expose them", async () => {
    const r = await admin("POST", "/licenses/generate", { count: 5, plan: "year", customer_name: "Acme", note: "batch A" });
    expect(r.status).toBe(201);
    expect(r.body.keys).toHaveLength(5);
    const keys = r.body.keys.map((k: any) => k.key);
    expect(new Set(keys).size).toBe(5);
    for (const k of keys) expect(k).toMatch(/^LOUT(-[0-9A-HJKMNP-TV-Z]{4}){5}$/);
    const list = await admin("GET", "/licenses?limit=50");
    expect(list.body.total).toBe(5);
    for (const k of keys) expect(list.text.includes(k)).toBe(false);
    expect(list.body.licenses[0]).toMatchObject({ status: "unused", plan: "year", customer_name: "Acme", notes: "batch A" });
  });

  it("validates input", async () => {
    for (const body of [{ plan: "month" }, { plan: "week", count: 0 }, { plan: "week", count: 501 }, { plan: "week", customer_email: "nope" }, { plan: "week", redeem_by: 5 }]) {
      expect((await admin("POST", "/licenses/generate", body)).status).toBe(400);
    }
  });

  it("list search and filters", async () => {
    await admin("POST", "/licenses/generate", { count: 2, plan: "week", customer_name: "Alice Smith" });
    await admin("POST", "/licenses/generate", { count: 1, plan: "lifetime", customer_name: "Bob", customer_email: "bob@example.com" });
    expect((await admin("GET", "/licenses?q=alice")).body.total).toBe(2);
    expect((await admin("GET", "/licenses?q=bob%40example")).body.total).toBe(1);
    expect((await admin("GET", "/licenses?plan=lifetime")).body.total).toBe(1);
    expect((await admin("GET", "/licenses?status=active")).body.total).toBe(0);
    expect((await admin("GET", "/licenses?q=%25")).body.total).toBe(0); // wildcard is escaped
    expect((await admin("GET", "/licenses?status=bogus")).status).toBe(400);
  });
});

describe("email", () => {
  it("template mode returns a ready-to-send subject+body and never invents a support address", async () => {
    const { key, id } = await makeKey("year", { customer_name: "Dana", customer_email: "dana@example.com" });
    const r = await admin("POST", `/licenses/${id}/email`, { key });
    expect(r.status).toBe(200);
    expect(r.body.email.mode).toBe("template");
    expect(r.body.email.subject).toContain("license key");
    for (const s of [key, "1 year", "Arth", "support@example.test", "https://example.test/download", "Hi Dana"]) {
      expect(r.body.email.body).toContain(s);
    }
    expect(r.body.email.body).not.toContain("gmail");
    // template mode alone does not mark as sent; mark-emailed does, then a resend needs confirm
    expect((await admin("POST", `/licenses/${id}/email`, { key })).status).toBe(200);
    await admin("POST", `/licenses/${id}/mark-emailed`, { to: "dana@example.com" });
    const again = await admin("POST", `/licenses/${id}/email`, { key });
    expect(again.status).toBe(409);
    expect(again.body.error.code).toBe("already_emailed");
    expect((await admin("POST", `/licenses/${id}/email`, { key, confirm: true })).status).toBe(200);
  });

  it("omits the support line when SUPPORT_EMAIL is not configured", async () => {
    E.SUPPORT_EMAIL = "";
    const { key, id } = await makeKey("week");
    const r = await admin("POST", `/licenses/${id}/email`, { key });
    expect(r.body.email.body).not.toContain("Contact");
  });

  it("refuses a key that does not belong to the license", async () => {
    const a = await makeKey("week");
    const b = await makeKey("week");
    expect((await admin("POST", `/licenses/${a.id}/email`, { key: b.key })).status).toBe(400);
    expect((await admin("POST", `/licenses/${a.id}/email`, { key: "junk" })).status).toBe(400);
  });

  it("provider mode sends through Resend (mocked), logs it, blocks duplicates unless confirmed", async () => {
    E.RESEND_API_KEY = "re_test_123";
    E.FROM_EMAIL = "LeadOutreach <keys@example.test>";
    const calls: any[] = [];
    const real = globalThis.fetch;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) => {
      if (String(input).startsWith("https://api.resend.com/")) {
        calls.push({ url: String(input), init });
        return new Response(JSON.stringify({ id: "msg_1" }), { status: 200 });
      }
      return real(input, init);
    });
    const { key, id } = await makeKey("week", { customer_email: "u@example.com" });
    const r = await admin("POST", `/licenses/${id}/email`, { key });
    expect(r.body.email).toMatchObject({ mode: "resend", status: "sent", to: "u@example.com" });
    expect(calls).toHaveLength(1);
    expect(calls[0].init.headers.authorization).toBe("Bearer re_test_123");
    const sent = JSON.parse(calls[0].init.body);
    expect(sent).toMatchObject({ from: "LeadOutreach <keys@example.test>", to: ["u@example.com"] });
    expect(sent.text).toContain(key);
    expect((await admin("POST", `/licenses/${id}/email`, { key })).status).toBe(409);
    expect(calls).toHaveLength(1);
    const log = (await E.DB.prepare("SELECT * FROM email_log WHERE license_id = ?").bind(id).all()).results as any[];
    expect(log.map((l) => l.status)).toEqual(["sent"]);
    expect(JSON.stringify(log)).not.toContain(key);
    expect((await E.DB.prepare("SELECT emailed_at FROM licenses WHERE id = ?").bind(id).first()).emailed_at).toBeTruthy();
  });

  it("provider failures are recorded and do not mark the key as emailed", async () => {
    E.RESEND_API_KEY = "re_test_123";
    E.FROM_EMAIL = "keys@example.test";
    const real = globalThis.fetch;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) =>
      String(input).startsWith("https://api.resend.com/") ? new Response("nope", { status: 422 }) : real(input, init));
    const { key, id } = await makeKey("week", { customer_email: "u@example.com" });
    const r = await admin("POST", `/licenses/${id}/email`, { key });
    expect(r.body.ok).toBe(false);
    expect(r.body.email.status).toBe("failed");
    expect((await E.DB.prepare("SELECT emailed_at FROM licenses WHERE id = ?").bind(id).first()).emailed_at).toBeNull();
    expect((await admin("GET", "/email-log")).body.entries[0].status).toBe("failed");
  });

  it("bulk generate + email: one recipient per key", async () => {
    E.RESEND_API_KEY = "re_test_123";
    E.FROM_EMAIL = "keys@example.test";
    const to: string[] = [];
    const real = globalThis.fetch;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input: any, init?: any) => {
      if (String(input).startsWith("https://api.resend.com/")) {
        to.push(JSON.parse(init.body).to[0]);
        return new Response("{}", { status: 200 });
      }
      return real(input, init);
    });
    const r = await admin("POST", "/licenses/generate", { plan: "lifetime", emails: ["a@example.com", "b@example.com"], email: true });
    expect(r.status).toBe(201);
    expect(r.body.count).toBe(2);
    expect(to).toEqual(["a@example.com", "b@example.com"]);
    expect(r.body.keys.map((k: any) => k.email.status)).toEqual(["sent", "sent"]);
  });

  it("bulk generate in template mode returns one template per key", async () => {
    const r = await admin("POST", "/licenses/generate", { plan: "week", count: 2, email: true, customer_email: "z@example.com" });
    expect(r.body.email_mode).toBe("template");
    for (const k of r.body.keys) expect(k.email.body).toContain(k.key);
  });
});

describe("usage ingest, rollups and stats", () => {
  it("stores the latest snapshot and rolls up daily counters", async () => {
    setTime(T0);
    const { key, id } = await makeKey("year");
    const a = await activate(key, machine(), { stats_opt_in: true });
    const v1 = await validate(a.body.token, machine(), { usage: usage() });
    expect(v1.status).toBe(200);
    setTime(T0 + 3600);
    await validate(a.body.token, machine(), { usage: usage({ launches_since_last: 2, leads_added_since_last: 10, leads_total: 1510, messages_sent_since_last: 5 }) });
    const d = (await admin("GET", `/licenses/${id}`)).body;
    expect(d.license.stats_opt_in).toBe(1);
    expect(d.license.usage.leads_total).toBe(1510);
    expect(d.license.os).toBe("Windows 11");
    expect(d.usage_reports).toHaveLength(2);
    expect(d.usage_daily).toHaveLength(1);
    expect(d.usage_daily[0]).toMatchObject({ launches: 5, leads_added: 50, messages_sent: 30, messages_failed: 2, leads_total: 1510 });
  });

  it("treats usage as untrusted: unknown fields dropped, out-of-range ignored, strings clamped", async () => {
    const { key, id } = await makeKey("year");
    const a = await activate(key);
    await validate(a.body.token, machine(), {
      usage: { leads_total: 10, leads_added_since_last: -5, launches_since_last: 2e9, evil: "x", lead_names: ["Bob"], os: "<script>" + "x".repeat(100) },
    });
    const u = (await admin("GET", `/licenses/${id}`)).body.license.usage;
    expect(Object.keys(u).sort()).toEqual(["leads_total", "os"]);
    expect(u.os.length).toBeLessThanOrEqual(32);
    expect(u.os).not.toContain("<");
  });

  it("validate without usage clears the opt-in and the stored counters", async () => {
    const { key, id } = await makeKey("year");
    const a = await activate(key);
    await validate(a.body.token, machine(), { usage: usage() });
    await validate(a.body.token, machine());
    const l = (await admin("GET", `/licenses/${id}`)).body.license;
    expect(l.stats_opt_in).toBe(0);
    expect(l.usage).toBeNull();
  });

  it("overview, series, devices, heavy users and aggregates", async () => {
    setTime(T0);
    const k1 = await makeKey("year");
    const k2 = await makeKey("week");
    await makeKey("lifetime"); // stays unused
    const a1 = await activate(k1.key, machine("a"), { app_version: "1.2.3", stats_opt_in: true });
    const a2 = await activate(k2.key, machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") }), { app_version: "1.1.0" });
    await validate(a1.body.token, machine("a"), { usage: usage({ leads_total: 1000, leads_added_since_last: 100, messages_sent_since_last: 50 }) });
    setTime(T0 + 2 * DAY);
    await validate(a1.body.token, machine("a"), { usage: usage({ leads_total: 1200, leads_added_since_last: 200, messages_sent_since_last: 70 }), app_version: "1.3.0" });
    setTime(T0 + 9 * DAY); // week key expired; only a1 seen recently
    await validate(a1.body.token, machine("a"), { usage: usage({ leads_total: 1250, leads_added_since_last: 50, messages_sent_since_last: 10 }), app_version: "1.3.0" });

    const o = (await admin("GET", "/stats/overview")).body;
    expect(o.licenses.by_status).toEqual({ unused: 1, active: 1, revoked: 0, expired: 1 });
    expect(o.licenses.by_plan).toEqual({ week: 1, year: 1, lifetime: 1, custom: 0 });
    expect(o.licenses.total).toBe(3);
    expect(o.licenses.unredeemed).toBe(1);
    expect(o.devices).toMatchObject({ total: 1, active_24h: 1, active_7d: 1, active_30d: 1 });
    expect(o.versions.find((v: any) => v.version === "1.3.0").n).toBe(1);
    expect(o.usage.leads_total).toBe(1250); // sum of opted-in ACTIVE licenses' latest counters
    expect(o.usage.last_30d.leads).toBe(350);
    expect(o.usage.last_7d.leads).toBe(50);
    expect(o.usage.last_30d.sent).toBe(130);
    expect(o.recent_activations).toHaveLength(2);

    const s = (await admin("GET", "/stats/series?days=14")).body.series;
    expect(s).toHaveLength(14);
    const at = (d: number) => s.find((x: any) => x.day === new Date((T0 + d * DAY) * 1000).toISOString().slice(0, 10));
    expect(at(0).dau).toBe(2); // both activated on day 0
    expect(at(2).dau).toBe(1);
    expect(at(2).wau).toBe(2);
    expect(at(9).mau).toBe(2);
    expect(at(9).launches).toBe(3);

    const devs = (await admin("GET", "/devices?active=24h")).body;
    expect(devs.total).toBe(1);
    expect(devs.devices[0]).toMatchObject({ license_id: k1.id, app_version: "1.3.0", os: "Windows 11" });
    expect(devs.devices[0].usage.leads_total).toBe(1250);
    expect((await admin("GET", "/devices?active=30d")).body.total).toBe(1);

    const heavy = (await admin("GET", "/stats/heavy-users")).body.users;
    expect(heavy[0]).toMatchObject({ id: k1.id, leads_added: 350, messages_sent: 130 });
    expect((await admin("GET", "/stats/countries")).status).toBe(200);
  });

  it("stores country from cf-ipcountry only, never the IP", async () => {
    const { key, id } = await makeKey("year");
    await post("/v1/activate", { key, machine: machine(), app_version: "1.0.0" }, { country: "de", ip: "198.51.100.77" });
    const d = (await admin("GET", `/licenses/${id}`)).body;
    expect(d.license.last_country).toBe("DE");
    const dump = JSON.stringify((await E.DB.prepare("SELECT * FROM activation_log").all()).results) + JSON.stringify((await E.DB.prepare("SELECT * FROM devices").all()).results);
    expect(dump).not.toContain("198.51.100.77");
  });
});

describe("announcements and releases", () => {
  const ann = (o: Record<string, unknown> = {}) => ({ title: "Hello", body: "World", level: "info", ...o });

  it("CRUD and validation", async () => {
    const c = await admin("POST", "/announcements", ann({ url: "https://example.com/x" }));
    expect(c.status).toBe(201);
    expect((await admin("GET", "/announcements")).body.announcements).toHaveLength(1);
    expect((await admin("PUT", `/announcements/${c.body.id}`, ann({ title: "Changed" }))).status).toBe(200);
    expect((await admin("GET", "/announcements")).body.announcements[0].title).toBe("Changed");
    for (const bad of [ann({ level: "loud" }), ann({ url: "javascript:alert(1)" }), ann({ title: "" }), ann({ min_version: "abc" }), ann({ plan: "gold" }), ann({ starts_at: T0, expires_at: T0 - 5 })]) {
      expect((await admin("POST", "/announcements", bad)).status).toBe(400);
    }
    expect((await admin("DELETE", `/announcements/${c.body.id}`)).status).toBe(200);
    expect((await admin("DELETE", `/announcements/${c.body.id}`)).status).toBe(404);
  });

  it("delivers to activate and validate, filtered by date, version, plan and enabled", async () => {
    setTime(T0);
    await admin("POST", "/announcements", ann({ title: "all" }));
    await admin("POST", "/announcements", ann({ title: "future", starts_at: T0 + 100 }));
    await admin("POST", "/announcements", ann({ title: "expiring", expires_at: T0 + 50 }));
    await admin("POST", "/announcements", ann({ title: "new-only", min_version: "1.3.0" }));
    await admin("POST", "/announcements", ann({ title: "old-only", max_version: "1.2.9" }));
    await admin("POST", "/announcements", ann({ title: "lifetime-only", plan: "lifetime" }));
    await admin("POST", "/announcements", ann({ title: "disabled", enabled: false }));
    const { key } = await makeKey("year");
    const a = await activate(key, machine(), { app_version: "1.2.3" });
    expect(a.body.announcements.map((x: any) => x.title).sort()).toEqual(["all", "expiring", "old-only"]);
    expect(a.body.announcements[0]).toHaveProperty("min_version");
    setTime(T0 + 60);
    const v = await validate(a.body.token, machine(), { app_version: "1.3.0" });
    expect(v.body.announcements.map((x: any) => x.title).sort()).toEqual(["all", "new-only"]);
    setTime(T0 + 200);
    expect((await validate(a.body.token, machine(), { app_version: "1.3.0" })).body.announcements.map((x: any) => x.title).sort()).toEqual(["all", "future", "new-only"]);
  });

  it("release manifest: null until set, then delivered; mandatory when below min_supported", async () => {
    const { key } = await makeKey("year");
    const a = await activate(key, machine(), { app_version: "1.0.0" });
    expect(a.body.release).toBeNull();
    const r = await admin("PUT", "/releases", { latest_version: "1.3.0", min_supported: "1.1.0", download_url: "https://example.com/dl", notes: "Fixes", mandatory: false });
    expect(r.status).toBe(201);
    const old = await validate(a.body.token, machine(), { app_version: "1.0.0" });
    expect(old.body.release).toEqual({ latest_version: "1.3.0", min_supported: "1.1.0", download_url: "https://example.com/dl", notes: "Fixes", mandatory: true, enforce_after: null });
    const ok = await validate(a.body.token, machine(), { app_version: "1.2.0" });
    expect(ok.body.release.mandatory).toBe(false);
    await admin("PUT", "/releases", { latest_version: "1.4.0", mandatory: true });
    expect((await validate(a.body.token, machine(), { app_version: "1.4.0" })).body.release.latest_version).toBe("1.4.0");
    expect((await admin("GET", "/releases")).body.history).toHaveLength(2);
    expect((await admin("PUT", "/releases", { latest_version: "x" })).status).toBe(400);
    expect((await admin("PUT", "/releases", { latest_version: "1.0", download_url: "ftp://x" })).status).toBe(400);
  });
});

describe("misc", () => {
  it("serves the admin SPA with a strict CSP", async () => {
    expect((await call("/admin", { redirect: "manual" })).status).toBe(308);
    const r = await call("/admin/");
    expect(r.status).toBe(200);
    expect(r.headers.get("content-security-policy")).toContain("default-src 'none'");
    expect(r.headers.get("x-frame-options")).toBe("DENY");
  });
  it("unknown paths 404 with JSON", async () => {
    expect((await call("/nope")).status).toBe(404);
    expect((await admin("GET", "/nope")).status).toBe(404);
  });
});
