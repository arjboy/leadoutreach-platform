import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { exports } from "cloudflare:workers";
import { LiveHub, eligible, shardFor } from "../src/live";
import { E, activate, admin, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const DAY = 86400;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const other = (n: string) => machine(n, { guid: n.repeat(64), cpu: "8".repeat(64), disk: "7".repeat(64), board: "6".repeat(64) });

beforeEach(async () => {
  await resetDb();
  E.LIVE_CONNECT_PER_MIN = "1000";
  E.RATE_IP_PER_MIN = "1000";
  E.FAIL_LOCK_PER_HOUR = "1000";
});
afterEach(realTime);

async function connect(token: string | null, extra: Record<string, string> = {}) {
  const headers: Record<string, string> = { upgrade: "websocket", "cf-connecting-ip": "203.0.113.9", ...extra };
  if (token) headers.authorization = "Bearer " + token;
  return (exports as any).default.fetch(new Request("https://lic.test/v1/live", { headers })) as Promise<Response>;
}
class Sock {
  msgs: any[] = [];
  closed: { code: number } | null = null;
  constructor(public ws: WebSocket) {
    ws.accept();
    ws.addEventListener("message", (e) => {
      try {
        this.msgs.push(JSON.parse(String(e.data)));
      } catch {} // "pong"
    });
    ws.addEventListener("close", (e) => (this.closed = { code: e.code }));
  }
  async waitFor(pred: (m: any) => boolean, ms = 3000) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      const m = this.msgs.find(pred);
      if (m) return m;
      await sleep(15);
    }
    return null;
  }
  async quiet(ms = 250) {
    await sleep(ms);
  }
}
async function live(plan = "week", m = machine(), extra: Record<string, unknown> = {}) {
  const { key, id } = await makeKey(plan);
  const a = await activate(key, m, extra);
  const res = await connect(a.body.token);
  expect(res.status).toBe(101);
  const s = new Sock((res as any).webSocket);
  expect(await s.waitFor((x) => x.type === "hello")).toBeTruthy();
  return { s, id, token: a.body.token as string, key };
}

describe("GET /v1/live authentication", () => {
  it("refuses a plain request, missing/garbled/foreign tokens", async () => {
    const plain = await (exports as any).default.fetch(new Request("https://lic.test/v1/live"));
    expect(plain.status).toBe(426);
    expect((await connect(null)).status).toBe(401);
    expect((await connect("LGT1.abc.def")).status).toBe(401);
    expect((await connect("x".repeat(5000))).status).toBe(401);
    const { key } = await makeKey("week");
    const a = await activate(key);
    const [p, body, sig] = a.body.token.split(".");
    const tampered = `${p}.${body.slice(0, -2)}AA.${sig}`;
    expect((await connect(tampered)).status).toBe(401);
  });
  it("refuses revoked, expired-token and released (deactivated) licenses; accepts a valid one", async () => {
    const good = await live();
    expect(good.s.closed).toBeNull();

    const { key, id } = await makeKey("week");
    const a = await activate(key, other("c"));
    await admin("POST", `/licenses/${id}/revoke`);
    const r = await connect(a.body.token);
    expect(r.status).toBe(403);
    expect((await r.json() as any).error.code).toBe("revoked");

    const k2 = await makeKey("year");
    const a2 = await activate(k2.key, other("d"));
    await admin("POST", `/licenses/${k2.id}/reset-device`);
    expect(((await (await connect(a2.body.token)).json()) as any).error.code).toBe("machine_mismatch");

    const k3 = await makeKey("week");
    const a3 = await activate(k3.key, other("e"));
    setTime(Math.floor(Date.now() / 1000) + 8 * DAY); // past the 7-day offline grace
    const e = await connect(a3.body.token);
    expect(e.status).toBe(401);
    expect(((await e.json()) as any).error.code).toBe("token_expired");
  });
  it("client-supplied x-lg-* headers cannot forge a session", async () => {
    const r = await connect(null, { "x-lg-license": "lic_forged", "x-lg-plan": "lifetime", "x-lg-exp": "9999999999" });
    expect(r.status).toBe(401);
  });
});

describe("broadcast on publish", () => {
  it("pushes a new announcement to eligible sockets only (plan and version targeting)", async () => {
    const week = await live("week", machine("a"), { app_version: "1.2.3" });
    const year = await live("year", other("f"), { app_version: "1.2.3" });
    const r = await admin("POST", "/announcements", { title: "Hi", body: "Only week", level: "warning", plan: "week", url: "https://example.test/x" });
    expect(r.status).toBe(201);
    const m = await week.s.waitFor((x) => x.type === "announcement");
    expect(m).toMatchObject({ type: "announcement", id: r.body.id, level: "warning", title: "Hi", body: "Only week", url: "https://example.test/x", plan: "week" });
    await year.s.quiet();
    expect(year.s.msgs.some((x) => x.type === "announcement")).toBe(false);

    const v = await admin("POST", "/announcements", { title: "Future", body: "needs 2.0", min_version: "2.0.0" });
    await week.s.quiet();
    expect(week.s.msgs.some((x) => x.id === v.body.id)).toBe(false);

    const all = await admin("POST", "/announcements", { title: "All", body: "everyone", max_version: "1.9.9" });
    expect(await week.s.waitFor((x) => x.id === all.body.id)).toBeTruthy();
    expect(await year.s.waitFor((x) => x.id === all.body.id)).toBeTruthy();
    expect(all.body.pushed).toBeGreaterThanOrEqual(2);
    week.s.ws.close();
    year.s.ws.close();
  });
  it("scheduled / disabled announcements are not pushed; edits, deletes and releases send refresh", async () => {
    const a = await live();
    const now = Math.floor(Date.now() / 1000);
    await admin("POST", "/announcements", { title: "Later", body: "x", starts_at: now + 3600 });
    await admin("POST", "/announcements", { title: "Off", body: "x", enabled: false });
    await a.s.quiet();
    expect(a.s.msgs.filter((x) => x.type === "announcement")).toHaveLength(0);
    const c = await admin("POST", "/announcements", { title: "Now", body: "x" });
    await a.s.waitFor((x) => x.id === c.body.id);
    a.s.msgs.length = 0;
    await admin("PUT", `/announcements/${c.body.id}`, { title: "Edited", body: "y" });
    expect(await a.s.waitFor((x) => x.type === "refresh")).toBeTruthy();
    a.s.msgs.length = 0;
    await admin("DELETE", `/announcements/${c.body.id}`);
    expect(await a.s.waitFor((x) => x.type === "refresh")).toBeTruthy();
    a.s.msgs.length = 0;
    await admin("PUT", "/releases", { latest_version: "9.9.9" });
    expect(await a.s.waitFor((x) => x.type === "refresh")).toBeTruthy();
    // D1 stays the source of truth: validate still returns the announcement a socket may have missed
    await admin("POST", "/announcements", { title: "Missed", body: "z" });
    const v = await validate(a.token);
    expect(v.body.announcements.map((x: any) => x.title)).toContain("Missed");
    a.s.ws.close();
  });
  it("revoking closes that license's socket after a refresh hint", async () => {
    const a = await live();
    await admin("POST", `/licenses/${a.id}/revoke`);
    expect(await a.s.waitFor((x) => x.type === "refresh")).toBeTruthy();
    await sleep(100);
    expect(a.s.closed?.code).toBe(4003);
  });
});

describe("socket policy", () => {
  it("closes on an oversized message; ignores small ones; a reconnect replaces the old socket", async () => {
    const a = await live();
    a.s.ws.send("x".repeat(300));
    await sleep(300);
    expect(a.s.closed?.code).toBe(1009);
    const b = await live("week", other("b"));
    const res = await connect(b.token);
    const again = new Sock((res as any).webSocket);
    await again.waitFor((x) => x.type === "hello");
    await sleep(100);
    expect(b.s.closed?.code).toBe(4000); // replaced
    again.ws.send("ping"); // auto-response, no wake-up needed
    await sleep(50);
    again.ws.close();
  });
  it("rate limits a chatty socket", async () => {
    const a = await live();
    for (let i = 0; i < 16; i++) a.s.ws.send("hi");
    await sleep(300);
    expect(a.s.closed?.code).toBe(1008);
  });
  it("uses the hibernation API (handlers on the class, no per-socket listeners)", async () => {
    for (const h of ["webSocketMessage", "webSocketClose", "webSocketError"]) expect(typeof (LiveHub.prototype as any)[h]).toBe("function");
    expect(String(LiveHub.prototype.fetch)).not.toContain("addEventListener");
  });
  it("live stats count connected sockets", async () => {
    const before = (await admin("GET", "/live")).body.connected;
    const a = await live();
    const r = await admin("GET", "/live");
    expect(r.body.connected).toBe(before + 1);
    expect(r.body.shards).toBeGreaterThan(0);
    a.s.ws.close();
  });
});

describe("pure helpers", () => {
  it("eligible(): plan, version bounds and token expiry", () => {
    const meta = { lic: "l", plan: "week", ver: "1.2.3", exp: 2000, w: 0, n: 0 };
    expect(eligible(meta, {}, 1000)).toBe(true);
    expect(eligible(meta, { plan: "year" }, 1000)).toBe(false);
    expect(eligible(meta, { plan: "week" }, 1000)).toBe(true);
    expect(eligible(meta, { min_version: "1.3.0" }, 1000)).toBe(false);
    expect(eligible(meta, { min_version: "1.2.3", max_version: "1.2.3" }, 1000)).toBe(true);
    expect(eligible(meta, { max_version: "1.2.2" }, 1000)).toBe(false);
    expect(eligible({ ...meta, ver: null }, { min_version: "9.0.0" }, 1000)).toBe(true); // unknown version: not excluded
    expect(eligible(meta, {}, 2000)).toBe(false);
  });
  it("shardFor is stable and spreads", () => {
    expect(shardFor("lic_abc", 4)).toBe(shardFor("lic_abc", 4));
    const seen = new Set(Array.from({ length: 200 }, (_, i) => shardFor("lic_" + i, 4)));
    expect(seen.size).toBe(4);
  });
});

describe("check interval setting", () => {
  it("defaults to 3600, is clamped 300..86400 and is returned by activate and validate", async () => {
    const { key } = await makeKey("week");
    const a = await activate(key);
    expect(a.body.check_interval_seconds).toBe(3600);
    expect(a.body.license.transfers_remaining).toBe(0);
    expect((await admin("GET", "/settings")).body).toMatchObject({ check_interval_seconds: 3600, min: 300, max: 86400 });
    expect((await admin("PUT", "/settings", { check_interval_seconds: 10 })).body.check_interval_seconds).toBe(300);
    expect((await validate(a.body.token)).body.check_interval_seconds).toBe(300);
    expect((await admin("PUT", "/settings", { check_interval_seconds: 10 ** 7 })).body.check_interval_seconds).toBe(86400);
    expect((await admin("PUT", "/settings", { check_interval_seconds: 1800 })).body.check_interval_seconds).toBe(1800);
    expect((await validate(a.body.token)).body.check_interval_seconds).toBe(1800);
    expect((await admin("PUT", "/settings", { check_interval_seconds: "soon" })).status).toBe(400);
    await E.DB.prepare("UPDATE settings SET value = 'garbage'").run(); // a corrupt row never breaks validate
    expect((await validate(a.body.token)).body.check_interval_seconds).toBe(3600);
  });
  it("validate still works with no /v1/live involved (polling fallback)", async () => {
    const { key } = await makeKey("year");
    const a = await activate(key);
    expect((await post("/v1/validate", { token: a.body.token, machine: machine(), app_version: "1.2.3" })).status).toBe(200);
  });
});
