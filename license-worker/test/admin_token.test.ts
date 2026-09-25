import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { E, admin, call, realTime, resetDb } from "./helpers";

const rotate = (token?: string, extra: any = {}) =>
  call("/admin/api/admin-token/rotate", {
    method: "POST",
    headers: { authorization: "Bearer " + (token ?? E.ADMIN_TOKEN) },
    ...extra,
  });
const withTok = (token: string, path = "/config") => call("/admin/api" + path, { headers: { authorization: "Bearer " + token } });
const creds = async () => (await E.DB.prepare("SELECT * FROM admin_credentials").all()).results as any[];

beforeEach(async () => {
  await resetDb();
  await E.DB.prepare("DELETE FROM admin_credentials").run();
  E.ADMIN_RATE_PER_MIN = "120";
});
afterEach(async () => {
  realTime();
  vi.restoreAllMocks();
  await E.DB.prepare("DELETE FROM admin_credentials").run();
});

describe("admin token rotation", () => {
  it("happy path: returns a new 43-char token once; old secret stops working, new works", async () => {
    const r = await rotate(undefined, { country: "IN" });
    expect(r.status).toBe(200);
    const tok = r.body.token as string;
    expect(tok).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect((await withTok(tok)).status).toBe(200);
    expect((await withTok(E.ADMIN_TOKEN)).status).toBe(401);
    const rows = await creds();
    expect(rows).toHaveLength(1);
    expect(rows[0].created_by_ip_country).toBe("IN");
  });

  it("old rotated token is rejected after the next rotation", async () => {
    const t1 = (await rotate()).body.token;
    const t2 = (await rotate(t1)).body.token;
    expect(t2).not.toBe(t1);
    expect((await withTok(t1)).status).toBe(401);
    expect((await withTok(t2)).status).toBe(200);
    expect(await creds()).toHaveLength(1);
  });

  it("secret is ignored while a DB credential exists; clearing the table restores it", async () => {
    const tok = (await rotate()).body.token;
    expect((await withTok(E.ADMIN_TOKEN)).status).toBe(401);
    await E.DB.prepare("DELETE FROM admin_credentials").run();
    expect((await withTok(E.ADMIN_TOKEN)).status).toBe(200);
    expect((await withTok(tok)).status).toBe(401);
  });

  it("stores only a salted hash and never logs or audits the raw token", async () => {
    const logs: string[] = [];
    for (const m of ["log", "info", "warn", "error"] as const) vi.spyOn(console, m).mockImplementation((...a: any[]) => void logs.push(a.join(" ")));
    const r = await rotate();
    const tok = r.body.token as string;
    const [row] = await creds();
    expect(row.token_hash).toMatch(/^[0-9a-f]{64}$/);
    expect(JSON.stringify(row)).not.toContain(tok);
    const audit = await E.DB.prepare("SELECT * FROM admin_audit").all();
    expect(JSON.stringify(audit.results)).not.toContain(tok);
    expect(logs.join("\n")).not.toContain(tok);
    const plain = Buffer.from(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(tok))).toString("hex");
    expect(row.token_hash).not.toBe(plain);
  });

  it("is audit-logged", async () => {
    await rotate();
    const a = await E.DB.prepare("SELECT * FROM admin_audit WHERE action='rotate_admin_token'").all();
    expect(a.results).toHaveLength(1);
  });

  it("refuses unauthorized callers and does not change the credential", async () => {
    for (const t of ["", "wrong-token-0123456789abcdef"]) {
      const r = await call("/admin/api/admin-token/rotate", { method: "POST", headers: t ? { authorization: "Bearer " + t } : {} });
      expect(r.status).toBe(401);
    }
    expect(await creds()).toHaveLength(0);
    expect((await admin("GET", "/config")).status).toBe(200);
  });

  it("only POST is accepted", async () => {
    const r = await call("/admin/api/admin-token/rotate", { method: "GET", headers: { authorization: "Bearer " + E.ADMIN_TOKEN } });
    expect(r.status).toBe(405);
    expect(await creds()).toHaveLength(0);
  });

  it("is hard rate limited", async () => {
    let tok = E.ADMIN_TOKEN;
    for (let i = 0; i < 5; i++) {
      const r = await rotate(tok);
      expect(r.status).toBe(200);
      tok = r.body.token;
    }
    const r = await rotate(tok);
    expect(r.status).toBe(429);
    expect((await withTok(tok)).status).toBe(200);
  });
});
