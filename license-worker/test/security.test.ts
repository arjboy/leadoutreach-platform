import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { E, activate, admin, call, hex, machine, makeKey, post, realTime, resetDb, setTime } from "./helpers";

const T0 = 1_800_000_000;
const DAY = 86400;

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.FAIL_LOCK_PER_HOUR = "1000";
  E.ADMIN_RATE_PER_MIN = "1000";
});
afterEach(realTime);

describe("security headers", () => {
  it.each(["/healthz", "/nope", "/v1/activate", "/admin/api/config", "/admin/"])("%s carries the hardening headers", async (p) => {
    const r = await call(p);
    expect(r.headers.get("x-content-type-options")).toBe("nosniff");
    expect(r.headers.get("strict-transport-security")).toMatch(/max-age=\d{7,}/);
    expect(r.headers.get("referrer-policy")).toBe("no-referrer");
    expect(r.headers.get("x-frame-options")).toBe("DENY");
    expect(r.headers.get("content-security-policy")).toContain("frame-ancestors 'none'");
    expect(r.headers.get("access-control-allow-origin")).toBeNull();
  });
  it("the admin page keeps its script/style CSP (not the API one)", async () => {
    const r = await call("/admin/");
    expect(r.headers.get("content-security-policy")).toContain("script-src 'self'");
  });
});

describe("admin authentication covers every route", () => {
  const routes: [string, string][] = [
    ["GET", "/config"], ["GET", "/stats/overview"], ["GET", "/stats/series"], ["GET", "/devices"], ["GET", "/licenses"],
    ["POST", "/licenses/generate"], ["GET", "/licenses/lic_000000000000"], ["PATCH", "/licenses/lic_000000000000"],
    ["POST", "/licenses/lic_000000000000/revoke"], ["POST", "/licenses/lic_000000000000/extend"],
    ["POST", "/licenses/lic_000000000000/email"], ["POST", "/licenses/lic_000000000000/transfers"], ["GET", "/announcements"], ["POST", "/announcements"],
    ["DELETE", "/announcements/a_000000000000"], ["GET", "/releases"], ["PUT", "/releases"], ["GET", "/audit"],
    ["GET", "/email-log"], ["POST", "/email-template"], ["GET", "/nonexistent"],
  ];
  it.each(routes)("%s %s without a token is 401", async (m, p) => {
    const r = await call("/admin/api" + p, { method: m, body: m === "GET" ? undefined : "{}" });
    expect(r.status).toBe(401);
  });
  it("a wrong, empty, or non-Bearer token is 401", async () => {
    for (const h of ["Bearer wrong-token-value-1234", "Bearer ", "Basic " + E.ADMIN_TOKEN, E.ADMIN_TOKEN]) {
      const r = await call("/admin/api/config", { headers: { authorization: h } });
      expect(r.status).toBe(401);
    }
  });
  it("a cross-origin browser request is refused even with the right token", async () => {
    const r = await call("/admin/api/config", { headers: { authorization: "Bearer " + E.ADMIN_TOKEN, origin: "https://evil.example" } });
    expect(r.status).toBe(403);
  });
});

describe("business logic", () => {
  it("a lapsed term cannot be re-bound after an admin device reset", async () => {
    setTime(T0);
    const { key, id } = await makeKey("week");
    await activate(key, machine("a"));
    setTime(T0 + 3 * DAY);
    expect((await admin("POST", `/licenses/${id}/reset-device`)).status).toBe(200);
    setTime(T0 + 10 * DAY); // term (7 days) is over
    const m2 = machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") });
    const r = await activate(key, m2);
    expect(r.status).toBe(403);
    expect(r.body.error.code).toBe("expired");
    const row = (await E.DB.prepare("SELECT status, machine_hash FROM licenses WHERE id = ?").bind(id).first()) as any;
    expect(row.status).toBe("expired");
    expect(row.machine_hash).toBeNull();
  });
  it("extend cannot be abused past the documented bounds", async () => {
    const { id } = await makeKey("week");
    for (const days of [0, -5, 3651, 1.5, "10; DROP TABLE licenses"]) {
      expect((await admin("POST", `/licenses/${id}/extend`, { days })).status).toBe(400);
    }
  });
});

describe("request size limits", () => {
  it("an oversized chunked public body is rejected without a content-length", async () => {
    const big = JSON.stringify({ key: "x".repeat(40000) });
    const r = await post("/v1/activate", JSON.parse(big));
    expect(r.status).toBe(400);
  });
  it("an oversized admin body is rejected", async () => {
    const r = await admin("POST", "/licenses/generate", { plan: "week", note: "x".repeat(70000) });
    expect(r.status).toBe(400);
  });
});

describe("input handling", () => {
  it("SQL metacharacters in list filters do not break or widen the query", async () => {
    await makeKey("week", { customer_name: "Alice" });
    const r = await admin("GET", "/licenses?q=" + encodeURIComponent("' OR 1=1 --"));
    expect(r.status).toBe(200);
    expect(r.body.total).toBe(0);
    const r2 = await admin("GET", "/licenses?q=%25");
    expect(r2.body.total).toBe(0); // % is escaped, not a wildcard
    expect((await admin("GET", "/licenses?sort=id;DROP TABLE licenses")).status).toBe(200);
    expect((await admin("GET", "/licenses?status=x' OR '1'='1")).status).toBe(400);
  });
  it("admin-supplied text is stored verbatim as data and returned as JSON (the dashboard renders with textContent)", async () => {
    const evil = '<img src=x onerror=alert(1)>';
    const { id } = await makeKey("week", { customer_name: evil, note: evil });
    const d = await admin("GET", `/licenses/${id}`);
    expect(d.headers.get("content-type")).toContain("application/json");
    expect(d.body.license.customer_name).toBe(evil);
  });
});
