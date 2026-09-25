import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { E, activate, admin, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const T0 = 1_800_000_000;
const DAY = 86400;
const other = () => machine("b", { guid: "9".repeat(64), cpu: "8".repeat(64), disk: "7".repeat(64), board: "6".repeat(64) });

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.FAIL_LOCK_PER_HOUR = "1000";
});
afterEach(realTime);

const deactivate = (token: string, m = machine(), extra: Record<string, unknown> = {}) =>
  post("/v1/deactivate", { token, machine: m, app_version: "1.2.3", ...extra });
const row = async (id: string) => (await E.DB.prepare("SELECT * FROM licenses WHERE id = ?").bind(id).first()) as any;

describe("POST /v1/deactivate", () => {
  it("defaults: year/lifetime get 1 transfer, week gets 0; generate can override", async () => {
    expect((await row((await makeKey("year")).id)).transfers_remaining).toBe(1);
    expect((await row((await makeKey("lifetime")).id)).transfers_remaining).toBe(1);
    expect((await row((await makeKey("week")).id)).transfers_remaining).toBe(0);
    expect((await row((await makeKey("week", { transfers: 2 })).id)).transfers_remaining).toBe(2);
    expect((await row((await makeKey("year", { transfers: 0 })).id)).transfers_remaining).toBe(0);
    expect((await admin("POST", "/licenses/generate", { plan: "year", transfers: -1 })).status).toBe(400);
    expect((await admin("POST", "/licenses/generate", { plan: "year", transfers: 1.5 })).status).toBe(400);
  });

  it("happy path: releases the binding, decrements, keeps the term, logs the event", async () => {
    setTime(T0);
    const { key, id } = await makeKey("year");
    const a = await activate(key, machine("a"));
    const before = await row(id);
    setTime(T0 + 5 * DAY);
    const r = await deactivate(a.body.token, machine("a"));
    expect(r.status).toBe(200);
    expect(r.body).toEqual({ ok: true, transfers_remaining: 0 });
    const after = await row(id);
    expect(after.machine_hash).toBeNull();
    expect(after.machine_parts_json).toBeNull();
    expect(after.status).toBe("unused");
    expect(after.transfers_used).toBe(1);
    expect(after.activated_at).toBe(before.activated_at);
    expect(after.expires_at).toBe(before.expires_at);
    const dev = await E.DB.prepare("SELECT released_at FROM devices WHERE license_id = ?").bind(id).first();
    expect(dev.released_at).toBe(T0 + 5 * DAY);
    const ev = await E.DB.prepare("SELECT * FROM activation_log WHERE license_id = ? AND event = 'deactivate'").bind(id).first();
    expect(ev.result).toBe("ok");
    expect((await validate(a.body.token, machine("a"))).body.error.code).toBe("machine_mismatch");
  });

  it("new machine can activate after release; term NOT reset; old machine refused after re-bind", async () => {
    setTime(T0);
    const { key } = await makeKey("year");
    const a = await activate(key, machine("a"));
    setTime(T0 + 30 * DAY);
    expect((await deactivate(a.body.token, machine("a"))).status).toBe(200);
    setTime(T0 + 31 * DAY);
    const b = await activate(key, other());
    expect(b.status).toBe(200);
    expect(b.body.license.expires_at).toBe(a.body.license.expires_at);
    expect(b.body.license.activated_at).toBe(a.body.license.activated_at);
    const back = await activate(key, machine("a"));
    expect(back.status).toBe(403);
    expect(back.body.error.code).toBe("key_already_used");
    expect((await validate(a.body.token, machine("a"))).body.error.code).toBe("machine_mismatch");
  });

  it("no_transfers_left: week default and exhausted", async () => {
    const wk = await makeKey("week");
    const a = await activate(wk.key, machine("a"));
    const r = await deactivate(a.body.token, machine("a"));
    expect(r.status).toBe(403);
    expect(r.body.error.code).toBe("no_transfers_left");
    expect((await row(wk.id)).status).toBe("active");

    const yr = await makeKey("year");
    const y1 = await activate(yr.key, machine("a"));
    expect((await deactivate(y1.body.token, machine("a"))).status).toBe(200);
    const y2 = await activate(yr.key, other());
    expect((await deactivate(y2.body.token, other())).body.error.code).toBe("no_transfers_left");
  });

  it("refuses wrong machine, garbage token, and released tokens with uniform errors", async () => {
    const { key } = await makeKey("year");
    const a = await activate(key, machine("a"));
    const wrong = await deactivate(a.body.token, other());
    expect(wrong.status).toBe(403);
    expect(wrong.body.error.code).toBe("machine_mismatch");
    const bad = await deactivate("garbage", machine("a"));
    expect(bad.status).toBe(400);
    expect(bad.body.error.code).toBe("bad_token");
    expect(Object.keys(bad.body)).toEqual(["error"]);
    expect(Object.keys(bad.body.error).sort()).toEqual(["code", "message"]);
    expect((await deactivate(a.body.token, { id_hash: "zz", parts: {} } as any)).body.error.code).toBe("bad_request");
    expect((await deactivate(a.body.token, machine("a"))).status).toBe(200);
    expect((await deactivate(a.body.token, machine("a"))).body.error.code).toBe("machine_mismatch");
  });

  it("revoked and expired licenses cannot deactivate; no transfer is spent", async () => {
    setTime(T0);
    const r1 = await makeKey("year");
    const a1 = await activate(r1.key, machine("a"));
    await admin("POST", `/licenses/${r1.id}/revoke`);
    expect((await deactivate(a1.body.token, machine("a"))).body.error.code).toBe("revoked");
    expect((await row(r1.id)).transfers_remaining).toBe(1);

    const r2 = await makeKey("year");
    const a2 = await activate(r2.key, machine("a"));
    setTime(T0 + 400 * DAY);
    const exp = await deactivate(a2.body.token, machine("a"));
    expect(exp.status).toBe(403);
    expect(exp.body.error.code).toBe("expired");
    expect((await row(r2.id)).transfers_remaining).toBe(1);
  });

  it("is rate limited per IP and per license", async () => {
    const { key } = await makeKey("year", { transfers: 5 });
    const a = await activate(key, machine("a"));
    E.RATE_IP_PER_MIN = "2";
    await deactivate("x", machine("a"));
    await deactivate("x", machine("a"));
    const r = await deactivate("x", machine("a"));
    expect(r.status).toBe(429);
    expect(r.body.error.code).toBe("rate_limited");
    E.RATE_IP_PER_MIN = "1000";
    E.RATE_KEY_PER_MIN = "2";
    await deactivate(a.body.token, other());
    await deactivate(a.body.token, other());
    expect((await deactivate(a.body.token, machine("a"))).status).toBe(429);
  });
});

describe("admin transfers", () => {
  it("adjusts remaining transfers, audit-logs, and validates", async () => {
    const { key, id } = await makeKey("week");
    const a = await activate(key, machine("a"));
    expect((await deactivate(a.body.token, machine("a"))).body.error.code).toBe("no_transfers_left");
    const r = await admin("POST", `/licenses/${id}/transfers`, { value: 2 });
    expect(r.status).toBe(200);
    expect(r.body.transfers_remaining).toBe(2);
    expect((await deactivate(a.body.token, machine("a"))).body.transfers_remaining).toBe(1);
    const d = await admin("GET", `/licenses/${id}`);
    expect(d.body.license.transfers_remaining).toBe(1);
    expect(d.body.license.transfers_used).toBe(1);
    const audit = await admin("GET", "/audit");
    const e = audit.body.entries.find((x: any) => x.action === "set_transfers");
    expect(e.target).toBe(id);
    expect(JSON.parse(e.detail_json)).toEqual({ was: 0, now: 2 });
    for (const bad of [-1, 101, 1.5, "2", null]) {
      expect((await admin("POST", `/licenses/${id}/transfers`, { value: bad })).status).toBe(400);
    }
    expect((await admin("POST", "/licenses/lic_ffffffffffff/transfers", { value: 1 })).status).toBe(404);
  });
});
