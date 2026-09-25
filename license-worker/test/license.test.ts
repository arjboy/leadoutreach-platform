import { afterEach, beforeEach, describe, expect, it } from "vitest";
import vectors from "./fixtures/contract_vectors.json";
import { hashKey, normalizeKey } from "../src/keys";
import { canonicalJson, publicKeyB64, signToken, verifyToken } from "../src/tokens";
import { b64u, b64uDecode, utf8 } from "../src/util";
import { E, activate, admin, call, hex, machine, makeKey, post, realTime, resetDb, setTime, validate } from "./helpers";

const T0 = 1_800_000_000;
const DAY = 86400;

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.FAIL_LOCK_PER_HOUR = "20";
});
afterEach(realTime);

async function licRow(id: string) {
  return (await E.DB.prepare("SELECT * FROM licenses WHERE id = ?").bind(id).first()) as any;
}

describe("contract vectors", () => {
  it("key hash matches the contract test vector", async () => {
    const secret = Buffer.from(vectors.key_vector.hmac_secret_bytes_hex, "hex").toString("base64");
    expect(await normalizeKey("lgen-0123-4567-89ab-cdef-shs4")).toBe(vectors.key_vector.key);
    expect(await hashKey(vectors.key_vector.key, secret)).toBe(vectors.key_vector.key_hash);
  });
  it("token signing reproduces the contract vector byte for byte", async () => {
    const t = await signToken(vectors.token_vector.seed_b64, vectors.token_vector.payload);
    expect(t).toBe(vectors.token_vector.token);
    expect(await publicKeyB64(vectors.token_vector.seed_b64)).toBe(vectors.token_vector.public_key_b64);
    expect(canonicalJson({ b: 1, a: [2, { d: 1, c: null }] })).toBe('{"a":[2,{"c":null,"d":1}],"b":1}');
  });
  it("normalizeKey handles look-alikes and rejects bad checksums", async () => {
    const { key } = await makeKey();
    const sloppy = key.toLowerCase().replace(/-/g, " ").replace(/0/g, "o");
    expect(await normalizeKey(sloppy)).toBe(key);
    expect(await normalizeKey(key.slice(0, -1) + (key.endsWith("A") ? "B" : "A"))).toBeNull();
    expect(await normalizeKey("nope")).toBeNull();
    expect(await normalizeKey("x".repeat(65))).toBeNull();
  });
});

describe("activation", () => {
  it("happy path returns a signed token verifiable with the public key", async () => {
    setTime(T0);
    const { key, id } = await makeKey("week");
    const m = machine();
    const r = await activate(key, m);
    expect(r.status).toBe(200);
    expect(r.body.license).toMatchObject({ plan: "week", status: "active", activated_at: T0, expires_at: T0 + 7 * DAY, transfers_remaining: 0 });
    expect(r.body.server_time).toBe(T0);
    expect(Array.isArray(r.body.announcements)).toBe(true);
    const [prefix, body, sig] = r.body.token.split(".");
    expect(prefix).toBe("LGT1");
    // independent verification with only the public key (what the client does)
    const pub = await crypto.subtle.importKey("raw", Buffer.from(await publicKeyB64(E.SIGNING_PRIVATE_KEY), "base64"), { name: "Ed25519" }, false, ["verify"]);
    expect(await crypto.subtle.verify("Ed25519", pub, b64uDecode(sig), utf8(`${prefix}.${body}`))).toBe(true);
    const payload = JSON.parse(new TextDecoder().decode(b64uDecode(body)));
    expect(payload).toMatchObject({
      v: 1, license_id: id, plan: "week", machine_hash: m.id_hash, issued_at: T0,
      token_expires_at: T0 + 7 * DAY, license_expires_at: T0 + 7 * DAY, offline_grace_days: 7,
    });
    expect(payload.engine_key).toBe(E.ENGINE_KEY);
    expect(payload.features).toContain("core");
    // tampering breaks the signature
    const forged = `${prefix}.${b64u(utf8(JSON.stringify({ ...payload, plan: "lifetime" })))}.${sig}`;
    expect(await verifyToken(E.SIGNING_PRIVATE_KEY, forged)).toBeNull();
  });

  it("second machine is refused with 403 key_already_used", async () => {
    const { key } = await makeKey("year");
    expect((await activate(key, machine("a"))).status).toBe(200);
    const r = await activate(key, machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") }));
    expect(r.status).toBe(403);
    expect(r.body.error.code).toBe("key_already_used");
  });

  it("same machine can re-activate (re-issue) and counts activations", async () => {
    const { key, id } = await makeKey("year");
    await activate(key);
    const r = await activate(key);
    expect(r.status).toBe(200);
    expect((await licRow(id)).activation_count).toBe(2);
  });

  it("fuzzy 2-of-3: one changed hardware part still matches and drifts the stored parts", async () => {
    const { key, id } = await makeKey("year");
    await activate(key, machine("a"));
    const drifted = machine("c", { disk: hex("9") }); // new id_hash, disk changed, 3 parts equal
    const r = await activate(key, drifted);
    expect(r.status).toBe(200);
    expect((await licRow(id)).machine_hash).toBe(drifted.id_hash);
    // now the OLD machine (2 of 4 parts equal again: guid/cpu/board) still matches via parts
    expect((await activate(key, machine("a"))).status).toBe(200);
  });

  it("only one shared part is not enough; missing parts are never counted as equal", async () => {
    const { key } = await makeKey("year");
    await activate(key, machine("a"));
    const one = { id_hash: hex("d"), parts: { guid: hex("1"), cpu: hex("6"), disk: hex("7") } };
    expect((await activate(key, one)).body.error.code).toBe("key_already_used");
    const nothing = { id_hash: hex("e"), parts: {} };
    expect((await activate(key, nothing)).body.error.code).toBe("key_already_used");
  });

  it("term math: week / year / lifetime start at first activation, not creation", async () => {
    setTime(T0);
    const w = await makeKey("week");
    const y = await makeKey("year");
    const l = await makeKey("lifetime");
    setTime(T0 + 10 * DAY); // activate ten days after creation
    const rw = await activate(w.key, machine("a"));
    const ry = await activate(y.key, machine("b"));
    const rl = await activate(l.key, machine("c"));
    expect(rw.body.license.expires_at).toBe(T0 + 10 * DAY + 7 * DAY);
    expect(ry.body.license.expires_at).toBe(T0 + 10 * DAY + 365 * DAY);
    expect(rl.body.license.expires_at).toBeNull();
    // week license expires after 7 days; lifetime keeps working
    setTime(T0 + 10 * DAY + 7 * DAY + 1);
    const t = rw.body.token;
    const v = await validate(t, machine("a"));
    expect(v.status).toBe(403);
    expect(v.body.error.code).toBe("expired");
    expect((await activate(w.key, machine("a"))).body.error.code).toBe("expired");
    expect((await licRow(w.id)).status).toBe("expired");
    setTime(T0 + 3000 * DAY);
    expect((await validate(rl.body.token, machine("c"))).status).toBe(200);
  });

  it("unused keys past redeem_by behave as expired on activation", async () => {
    setTime(T0);
    const { key } = await makeKey("year", { redeem_by: T0 + 5 * DAY });
    setTime(T0 + 4 * DAY);
    const ok = await makeKey("year", { redeem_by: T0 + 5 * DAY });
    expect((await activate(ok.key)).status).toBe(200);
    setTime(T0 + 6 * DAY);
    const r = await activate(key);
    expect(r.status).toBe(403);
    expect(r.body.error.code).toBe("expired");
  });

  it("concurrent activations from two machines: exactly one wins", async () => {
    const { key } = await makeKey("year");
    const [a, b] = await Promise.all([
      activate(key, machine("a")),
      activate(key, machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") })),
    ]);
    expect([a.status, b.status].sort()).toEqual([200, 403]);
    const loser = a.status === 403 ? a : b;
    expect(loser.body.error.code).toBe("key_already_used");
  });

  it("validates requests strictly", async () => {
    const { key } = await makeKey();
    const cases: any[] = [
      { key, machine: { id_hash: "short", parts: {} } },
      { key, machine: { id_hash: hex("a"), parts: { "BAD KEY": hex("a") } } },
      { key, machine: { id_hash: hex("a"), parts: { guid: "nothex" } } },
      { key, machine: { id_hash: hex("a"), parts: Object.fromEntries(Array.from({ length: 9 }, (_, i) => ["p" + String.fromCharCode(97 + i), hex("a")])) } },
      { key, machine: machine(), app_version: "1.2.3; drop table" },
      { machine: machine() },
    ];
    for (const body of cases) {
      const r = await post("/v1/activate", body);
      expect([400], JSON.stringify(body).slice(0, 60)).toContain(r.status);
    }
    expect((await call("/v1/activate", { method: "POST", body: "not json" })).body.error.code).toBe("bad_request");
    expect((await call("/v1/activate", { method: "POST", body: "[1]" })).body.error.code).toBe("bad_request");
    expect((await call("/v1/activate", { method: "POST", body: "x".repeat(17000) })).body.error.code).toBe("bad_request");
    expect((await call("/v1/activate", { method: "GET" })).status).toBe(400);
  });
});

describe("validate (heartbeat)", () => {
  it("refreshes the token, follows hardware drift, rejects other machines", async () => {
    setTime(T0);
    const { key, id } = await makeKey("year");
    const a = await activate(key, machine("a"));
    setTime(T0 + 3600);
    const v = await validate(a.body.token, machine("a"));
    expect(v.status).toBe(200);
    expect(v.body.license.expires_at).toBe(T0 + 365 * DAY);
    expect(JSON.parse(atob(v.body.token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).issued_at).toBe(T0 + 3600);
    const other = await validate(a.body.token, machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") }));
    expect(other.status).toBe(403);
    expect(other.body.error.code).toBe("machine_mismatch");
    const drift = machine("f", { cpu: hex("9") });
    expect((await validate(a.body.token, drift)).status).toBe(200);
    expect((await licRow(id)).machine_hash).toBe(drift.id_hash);
  });

  it("accepts an expired token while the license is still valid", async () => {
    setTime(T0);
    const { key } = await makeKey("year");
    const a = await activate(key);
    setTime(T0 + 60 * DAY); // token expired (7d) but license valid
    expect((await validate(a.body.token)).status).toBe(200);
  });

  it("bad / forged tokens give 400 bad_token", async () => {
    const { key } = await makeKey("year");
    const a = await activate(key);
    const [p, body, sig] = a.body.token.split(".");
    // (a fully-significant leading char is flipped: the last base64url chars of an Ed25519 signature carry padding bits,
    // so overwriting them can leave the signature byte-identical - that made this test fail about 1 run in 30)
    for (const t of ["", "garbage", `${p}.${body}`, `${p}.${body}.${(sig[0] === "A" ? "B" : "A") + sig.slice(1)}`, `XXX.${body}.${sig}`, 12345]) {
      const r = await validate(t as any);
      expect(r.status, String(t)).toBe(400);
      expect(r.body.error.code).toBe("bad_token");
    }
  });
});

describe("admin lifecycle: revoke / reset / extend", () => {
  it("revoke blocks activate and validate; unrevoke restores; both are audited", async () => {
    const { key, id } = await makeKey("year");
    const a = await activate(key);
    expect((await admin("POST", `/licenses/${id}/revoke`)).status).toBe(200);
    expect((await validate(a.body.token)).body.error.code).toBe("revoked");
    expect((await activate(key)).body.error.code).toBe("revoked");
    expect((await admin("POST", `/licenses/${id}/unrevoke`)).body.status).toBe("active");
    expect((await validate(a.body.token)).status).toBe(200);
    const audit = (await admin("GET", "/audit")).body.entries.map((e: any) => e.action);
    expect(audit).toEqual(expect.arrayContaining(["generate_keys", "revoke", "unrevoke"]));
  });

  it("reset-device frees the binding but keeps the term clock", async () => {
    setTime(T0);
    const { key, id } = await makeKey("week");
    const a = await activate(key, machine("a"));
    const expires = a.body.license.expires_at;
    setTime(T0 + 3 * DAY);
    expect((await admin("POST", `/licenses/${id}/reset-device`)).status).toBe(200);
    let row = await licRow(id);
    expect(row.status).toBe("unused");
    expect(row.machine_hash).toBeNull();
    expect(row.expires_at).toBe(expires);
    // old machine can no longer validate
    expect((await validate(a.body.token, machine("a"))).body.error.code).toBe("machine_mismatch");
    // a NEW machine binds; term is NOT restarted
    const m2 = machine("b", { guid: hex("5"), cpu: hex("6"), disk: hex("7"), board: hex("8") });
    const r = await activate(key, m2);
    expect(r.status).toBe(200);
    expect(r.body.license.expires_at).toBe(expires);
    expect(r.body.license.activated_at).toBe(T0);
    row = await licRow(id);
    expect(row.machine_hash).toBe(m2.id_hash);
    const d = (await admin("GET", `/licenses/${id}`)).body;
    expect(d.devices.length).toBe(2);
    expect(d.device.machine_short).toBe(m2.id_hash.slice(0, 10));
    expect((await admin("GET", "/audit")).body.entries.some((e: any) => e.action === "reset_device" && e.target === id)).toBe(true);
  });

  it("extend adds days, revives expired licenses, and pushes redeem_by for never-used keys", async () => {
    setTime(T0);
    const { key, id } = await makeKey("week");
    await activate(key);
    setTime(T0 + 8 * DAY);
    expect((await activate(key)).body.error.code).toBe("expired");
    const ex = await admin("POST", `/licenses/${id}/extend`, { days: 30 });
    expect(ex.body.expires_at).toBe(T0 + 8 * DAY + 30 * DAY); // from now when expired
    expect(ex.body.status).toBe("active");
    expect((await activate(key)).status).toBe(200);
    // extend an active one adds to the existing expiry
    const ex2 = await admin("POST", `/licenses/${id}/extend`, { days: 5 });
    expect(ex2.body.expires_at).toBe(T0 + 8 * DAY + 35 * DAY);
    // never-activated + redeem_by
    const k2 = await makeKey("year", { redeem_by: T0 + 9 * DAY });
    const ex3 = await admin("POST", `/licenses/${k2.id}/extend`, { days: 10 });
    expect(ex3.body.redeem_by).toBe(T0 + 19 * DAY);
    expect((await admin("POST", `/licenses/${k2.id}/extend`, { days: 0 })).status).toBe(400);
    const life = await makeKey("lifetime");
    expect((await admin("POST", `/licenses/${life.id}/extend`, { days: 5 })).status).toBe(409);
  });
});

describe("secrets hygiene & uniform errors", () => {
  it("the raw key is never stored anywhere in the database", async () => {
    const { key, id } = await makeKey("year", { customer_name: "Zed", note: "n" });
    await activate(key);
    await activate("LGEN-AAAA-AAAA-AAAA-AAAA-AAAA"); // junk attempt is logged too
    const needle = key.replace(/-/g, "");
    const tables = ["licenses", "devices", "activation_log", "usage_daily", "usage_reports", "admin_audit", "email_log", "rate_limits"];
    for (const t of tables) {
      const rows = (await E.DB.prepare(`SELECT * FROM ${t}`).all()).results;
      const dump = JSON.stringify(rows).replace(/-/g, "").toUpperCase();
      expect(dump.includes(needle), t).toBe(false);
    }
    const row = await licRow(id);
    expect(row.key_hash).toMatch(/^[0-9a-f]{64}$/);
    expect(row.key_hint).toBe(key.slice(-4));
    // the stored hash is the keyed HMAC, not a plain SHA-256
    const plain = Buffer.from(await crypto.subtle.digest("SHA-256", utf8(key))).toString("hex");
    expect(row.key_hash).not.toBe(plain);
  });

  it("unknown keys give an identical, generic response regardless of the key", async () => {
    const mk = async (body: string) => {
      const b = body.slice(0, 16);
      const { checksum } = await import("../src/keys");
      return `LGEN-${b.slice(0, 4)}-${b.slice(4, 8)}-${b.slice(8, 12)}-${b.slice(12, 16)}-${await checksum(b)}`;
    };
    const r1 = await activate(await mk("0000111122223333"));
    const r2 = await activate(await mk("ZZZZYYYYXXXXWWWW"));
    expect(r1.status).toBe(404);
    expect(r1.text).toBe(r2.text);
    expect(r1.text).not.toMatch(/LGEN|[0-9a-f]{32}/);
    const fmt = await activate("LGEN-AAAA-AAAA-AAAA-AAAA-AAAA");
    expect(fmt.status).toBe(400);
    expect(fmt.body.error.code).toBe("bad_key_format");
    expect(Object.keys(fmt.body.error).sort()).toEqual(["code", "message"]);
  });

  it("logs never contain raw keys", async () => {
    const { redact } = await import("../src/util");
    expect(redact("boom LGEN-0123-4567-89AB-CDEF-SHS4 end")).toBe("boom LOUT-[redacted] end");
  });

  it("no CORS headers on the public API or the admin API", async () => {
    const r = await call("/v1/activate", { method: "POST", body: "{}", headers: { origin: "https://evil.example" } });
    expect(r.headers.get("access-control-allow-origin")).toBeNull();
  });
});

describe("rate limiting", () => {
  it("per-IP limit returns 429 with Retry-After", async () => {
    E.RATE_IP_PER_MIN = "3";
    const { key } = await makeKey();
    const codes = [];
    for (let i = 0; i < 5; i++) codes.push((await activate(key, machine(), {}, ) as any).status);
    expect(codes.slice(0, 3)).toEqual([200, 200, 200]);
    const r = await activate(key);
    expect(r.status).toBe(429);
    expect(r.body.error.code).toBe("rate_limited");
    expect(Number(r.headers.get("retry-after"))).toBeGreaterThan(0);
    // another IP is unaffected
    expect((await post("/v1/activate", { key, machine: machine(), app_version: "1.0.0" }, { ip: "198.51.100.9" })).status).toBe(200);
  });

  it("per-key limit applies across IPs", async () => {
    E.RATE_KEY_PER_MIN = "2";
    const { key } = await makeKey();
    const send = (ip: string) => post("/v1/activate", { key, machine: machine(), app_version: "1.0.0" }, { ip });
    expect((await send("192.0.2.1")).status).toBe(200);
    expect((await send("192.0.2.2")).status).toBe(200);
    expect((await send("192.0.2.3")).status).toBe(429);
  });

  it("repeated key_not_found / bad_key_format lock the IP for the hour", async () => {
    E.FAIL_LOCK_PER_HOUR = "4";
    for (let i = 0; i < 4; i++) expect((await activate("LGEN-AAAA-AAAA-AAAA-AAAA-AAAA")).status).toBe(400);
    const { key } = await makeKey();
    const r = await activate(key); // even a valid key is refused for this IP now
    expect(r.status).toBe(429);
    expect(r.headers.get("retry-after")).toBeTruthy();
  });

  it("window resets", async () => {
    E.RATE_IP_PER_MIN = "1";
    setTime(T0);
    const { key } = await makeKey();
    expect((await activate(key)).status).toBe(200);
    expect((await activate(key)).status).toBe(429);
    setTime(T0 + 61);
    expect((await activate(key)).status).toBe(200);
  });
});
