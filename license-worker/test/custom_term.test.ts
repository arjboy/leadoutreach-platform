import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { E, activate, admin, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const T0 = 1_800_000_000;
const H = 3600;
const DAY = 86400;

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
});
afterEach(() => realTime());

const row = (id: string) => E.DB.prepare("SELECT * FROM licenses WHERE id=?1").bind(id).first();
const payloadOf = (token: string) => JSON.parse(Buffer.from(token.split(".")[1], "base64url").toString());

describe("custom term generation", () => {
  it("accepts term_seconds and term_value+unit, stores term, defaults transfers by length", async () => {
    const a = await makeKey("custom", { term_seconds: DAY });
    expect(await row(a.id)).toMatchObject({ plan: "custom", term_seconds: DAY, transfers_remaining: 0, expires_at: null });
    const b = await makeKey("custom", { term_value: 3, term_unit: "hours" });
    expect((await row(b.id)).term_seconds).toBe(3 * H);
    const c = await makeKey("custom", { term_value: 2, term_unit: "months" });
    expect(await row(c.id)).toMatchObject({ term_seconds: 60 * DAY, transfers_remaining: 1 });
    const d = await makeKey("custom", { term_value: 30, term_unit: "days" });
    expect((await row(d.id)).transfers_remaining).toBe(0);
    const e = await makeKey("custom", { term_seconds: DAY, transfers: 3 });
    expect((await row(e.id)).transfers_remaining).toBe(3);
  });

  it("validates the range 1 hour .. 10 years", async () => {
    for (const body of [
      {}, { term_seconds: H - 1 }, { term_seconds: 3650 * DAY + 1 }, { term_seconds: 3600.5 }, { term_seconds: "3600" },
      { term_value: 1, term_unit: "weeks" }, { term_value: 0, term_unit: "days" }, { term_value: 11, term_unit: "years" },
      { term_value: 0.5, term_unit: "hours" }, { term_value: 122, term_unit: "months" },
    ]) {
      const r = await admin("POST", "/licenses/generate", { plan: "custom", ...body });
      expect(r.status, JSON.stringify(body)).toBe(400);
    }
    expect((await admin("POST", "/licenses/generate", { plan: "custom", term_seconds: H })).status).toBe(201);
    expect((await admin("POST", "/licenses/generate", { plan: "custom", term_seconds: 3650 * DAY })).status).toBe(201);
  });

  it("leaves week/year/lifetime unchanged", async () => {
    const r = await admin("POST", "/licenses/generate", { plan: "week", term_seconds: 5 });
    expect(r.status).toBe(201);
    expect(r.body.keys[0].term_seconds).toBeUndefined();
    expect((await row(r.body.keys[0].id)).term_seconds).toBeNull();
  });
});

describe("custom term lifecycle", () => {
  it("term starts at first activation; server reports plan custom + term_seconds", async () => {
    setTime(T0);
    const { key, id } = await makeKey("custom", { term_seconds: DAY });
    setTime(T0 + 5 * DAY); // key sat unused for days: the clock has not started
    const r = await activate(key);
    expect(r.status).toBe(200);
    expect(r.body.license).toMatchObject({ plan: "custom", status: "active", expires_at: T0 + 6 * DAY, term_seconds: DAY });
    expect((await row(id)).expires_at).toBe(T0 + 6 * DAY);
  });

  it("expiry boundaries at 1 hour and 1 day", async () => {
    for (const secs of [H, DAY]) {
      setTime(T0);
      const { key } = await makeKey("custom", { term_seconds: secs });
      const m = machine(secs === H ? "b" : "c");
      const a = await activate(key, m);
      const tok = a.body.token;
      setTime(T0 + secs - 1);
      expect((await validate(tok, m)).status).toBe(200);
      setTime(T0 + secs);
      const r = await validate(tok, m);
      expect(r.status).toBe(403);
      expect(r.body.error.code).toBe("expired");
      expect((await activate(key, m)).body.error.code).toBe("expired");
    }
  });

  it("token never outlives the custom license (offline grace is capped)", async () => {
    setTime(T0);
    const { key } = await makeKey("custom", { term_seconds: H });
    const a = await activate(key);
    const payload = payloadOf(a.body.token);
    expect(payload.plan).toBe("custom");
    expect(payload.license_expires_at).toBe(T0 + H);
    expect(payload.token_expires_at).toBe(T0 + H);
    // longer terms keep the normal 7-day grace
    const y = await makeKey("custom", { term_seconds: 30 * DAY });
    const b = await activate(y.key, machine("d"));
    expect(payloadOf(b.body.token).token_expires_at).toBe(T0 + 7 * DAY);
  });

  it("revoke blocks validate and activate; stats, list and email handle custom", async () => {
    setTime(T0);
    const { key, id } = await makeKey("custom", { term_seconds: DAY });
    const a = await activate(key);
    expect((await admin("POST", `/licenses/${id}/revoke`)).status).toBe(200);
    expect((await validate(a.body.token)).body.error.code).toBe("revoked");
    expect((await activate(key)).body.error.code).toBe("revoked");
    const o = await admin("GET", "/stats/overview");
    expect(o.body.licenses.by_plan.custom).toBe(1);
    const t = await admin("POST", "/email-template", { key, plan: "custom", term_seconds: 2 * DAY });
    expect(t.body.email.body).toContain("valid for 2 days");
    const list = await admin("GET", "/licenses?plan=custom");
    expect(list.body.total).toBe(1);
    expect(list.body.licenses[0].term_seconds).toBe(DAY);
  });

  it("transfers: short terms default to none; explicit transfers keep the term clock", async () => {
    setTime(T0);
    const s = await makeKey("custom", { term_seconds: DAY });
    const m = machine("e");
    const a = await activate(s.key, m);
    const d1 = await post("/v1/deactivate", { token: a.body.token, machine: m, app_version: "1.2.3" });
    expect(d1.body.error.code).toBe("no_transfers_left");
    const t = await makeKey("custom", { term_seconds: DAY, transfers: 1 });
    const b = await activate(t.key, machine("f"));
    const d2 = await post("/v1/deactivate", { token: b.body.token, machine: machine("f"), app_version: "1.2.3" });
    expect(d2.status).toBe(200);
    expect((await row(t.id)).expires_at).toBe(T0 + DAY);
    const c = await activate(t.key, machine("9"));
    expect(c.body.license.expires_at).toBe(T0 + DAY);
  });
});
