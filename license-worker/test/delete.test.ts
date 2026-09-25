import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { E, activate, admin, call, machine, makeKey, realTime, resetDb, validate } from "./helpers";

beforeEach(async () => {
  await resetDb();
  E.RATE_IP_PER_MIN = "1000";
  E.RATE_KEY_PER_MIN = "1000";
  E.ADMIN_RATE_PER_MIN = "1000";
  E.RESEND_API_KEY = undefined;
  E.FROM_EMAIL = "";
});
afterEach(() => {
  realTime();
  vi.restoreAllMocks();
});

const count = async (t: string, id: string) => (await E.DB.prepare(`SELECT COUNT(*) AS n FROM ${t} WHERE license_id = ?1`).bind(id).first()).n;
const revoked = async (n: number) => {
  const out = [];
  for (let i = 0; i < n; i++) {
    const k = await makeKey();
    await admin("POST", `/licenses/${k.id}/revoke`);
    out.push(k);
  }
  return out;
};
const del = (ids: string[], extra: Record<string, unknown> = {}) => admin("POST", "/licenses/bulk-delete", { ids, confirm: true, ...extra });

describe("license deletion", () => {
  it("requires auth and confirm", async () => {
    const k = await makeKey();
    expect((await call("/admin/api/licenses/bulk-delete", { method: "POST", body: JSON.stringify({ ids: [k.id], confirm: true }) })).status).toBe(401);
    expect((await call(`/admin/api/licenses/${k.id}`, { method: "DELETE" })).status).toBe(401);
    expect((await admin("POST", "/licenses/bulk-delete", { ids: [k.id] })).status).toBe(400);
    expect((await admin("DELETE", `/licenses/${k.id}`)).status).toBe(400);
    expect((await admin("GET", `/licenses/${k.id}`)).status).toBe(200);
  });

  it("deletes one license (DELETE) and is idempotent", async () => {
    const [k] = await revoked(1);
    const r = await admin("DELETE", `/licenses/${k.id}`, { confirm: true });
    expect(r.body).toEqual({ deleted: 1, skipped_active: 0, not_found: 0 });
    expect((await admin("GET", `/licenses/${k.id}`)).status).toBe(404);
    const again = await admin("DELETE", `/licenses/${k.id}?confirm=true`);
    expect(again.status).toBe(200);
    expect(again.body).toEqual({ deleted: 0, skipped_active: 0, not_found: 1 });
  });

  it("bulk by ids reports not_found and dedupes", async () => {
    const ks = await revoked(3);
    const r = await del([ks[0].id, ks[1].id, ks[1].id, "lic_000000000000"]);
    expect(r.body).toEqual({ deleted: 2, skipped_active: 0, not_found: 1 });
    expect((await admin("GET", "/licenses")).body.total).toBe(1);
    expect((await del(["nope"])).status).toBe(400);
  });

  it("bulk by filter: status and older_than_days", async () => {
    const ks = await revoked(2);
    const u = await makeKey();
    await E.DB.prepare("UPDATE licenses SET created_at = created_at - ?2 WHERE id = ?1").bind(ks[0].id, 40 * 86400).run();
    const r1 = await admin("POST", "/licenses/bulk-delete", { filter: { status: "revoked", older_than_days: 30 }, confirm: true });
    expect(r1.body.deleted).toBe(1);
    const r2 = await admin("POST", "/licenses/bulk-delete", { filter: { status: "unused", older_than_days: 30 }, confirm: true });
    expect(r2.body.deleted).toBe(0);
    const r3 = await admin("POST", "/licenses/bulk-delete", { filter: { status: "revoked" }, confirm: true });
    expect(r3.body.deleted).toBe(1);
    expect((await admin("GET", `/licenses/${u.id}`)).status).toBe(200);
    expect((await admin("POST", "/licenses/bulk-delete", { filter: { status: "active" }, confirm: true })).status).toBe(400);
  });

  it("skips active without include_active; deletes with it; children removed; key_not_found afterwards", async () => {
    const k = await makeKey("year");
    const a = await activate(k.key, machine("a"), { stats_opt_in: true });
    expect(a.status).toBe(200);
    await post_usage(a.body.token);
    await E.DB.prepare("INSERT INTO email_log (ts, license_id, to_email, mode, status) VALUES (1,?1,'x@y.zz','template','prepared')").bind(k.id).run();
    expect(await count("devices", k.id)).toBeGreaterThan(0);
    expect(await count("activation_log", k.id)).toBeGreaterThan(0);

    const skip = await del([k.id]);
    expect(skip.body).toEqual({ deleted: 0, skipped_active: 1, not_found: 0 });
    expect((await admin("GET", `/licenses/${k.id}`)).status).toBe(200);

    const ok = await del([k.id], { include_active: true });
    expect(ok.body).toEqual({ deleted: 1, skipped_active: 0, not_found: 0 });
    for (const t of ["devices", "activation_log", "usage_reports", "usage_daily", "email_log"]) expect(await count(t, k.id)).toBe(0);
    const orphans = await E.DB.prepare("SELECT COUNT(*) AS n FROM devices WHERE license_id NOT IN (SELECT id FROM licenses)").first();
    expect(orphans.n).toBe(0);

    expect((await activate(k.key)).body.error.code).toBe("key_not_found");
    const v = await validate(a.body.token, machine("a"));
    expect(v.status).not.toBe(200);
    // stats still consistent
    const ov = (await admin("GET", "/stats/overview")).body;
    expect(ov.licenses.total).toBe(0);
    expect((await admin("GET", "/licenses")).body.total).toBe(0);
    expect((await admin("GET", "/devices")).body.total).toBe(0);
  });

  it("writes one audit entry with hints only, never hash or raw key", async () => {
    const ks = await revoked(3);
    const rows = await E.DB.prepare("SELECT key_hash FROM licenses").all();
    await del(ks.map((k) => k.id));
    const entries = (await admin("GET", "/audit")).body.entries.filter((e: any) => e.action === "license_delete");
    expect(entries.length).toBe(1);
    const blob = JSON.stringify(entries[0]);
    const d = JSON.parse(entries[0].detail_json);
    expect(d.deleted).toBe(3);
    expect(d.key_hints.sort()).toEqual(ks.map((k) => k.key.slice(-4)).sort());
    for (const r of rows.results as any[]) expect(blob).not.toContain(r.key_hash);
    for (const k of ks) expect(blob).not.toContain(k.key);
  });

  it("caps at 500 ids per request", async () => {
    const ids = Array.from({ length: 501 }, (_, i) => "lic_" + i.toString(16).padStart(12, "0"));
    expect((await del(ids)).status).toBe(400);
    const ok = Array.from({ length: 500 }, (_, i) => "lic_" + i.toString(16).padStart(12, "0"));
    const r = await del(ok);
    expect(r.body).toEqual({ deleted: 0, skipped_active: 0, not_found: 500 });
  });
});

async function post_usage(token: string) {
  const { post } = await import("./helpers");
  return post("/v1/validate", {
    token, machine: machine("a"), app_version: "1.2.3",
    usage: { launches_since_last: 1, active_days_30: 1, leads_total: 5, leads_added_since_last: 1, messages_sent_since_last: 1, messages_failed_since_last: 0, projects_count: 1, whatsapp_accounts: 0, email_accounts: 0, os: "Windows 11", app_version: "1.2.3" },
  });
}

describe("delete dry run", () => {
  it("counts without deleting or auditing", async () => {
    await revoked(2);
    const r = await admin("POST", "/licenses/bulk-delete", { filter: { status: "revoked" }, dry_run: true });
    expect(r.body).toMatchObject({ dry_run: true, would_delete: 2, by_status: { revoked: 2 } });
    expect((await admin("GET", "/licenses")).body.total).toBe(2);
    const a = (await admin("GET", "/audit")).body.entries.filter((e: any) => e.action === "license_delete");
    expect(a.length).toBe(0);
  });
});

describe("devices: hide inactive + remove records", () => {
  const setup = async () => {
    const a = await makeKey("year"); await activate(a.key, machine("a"));
    const b = await makeKey("year"); await activate(b.key, machine("b"));
    await admin("POST", `/licenses/${b.id}/revoke`);
    return { a, b };
  };
  it("lists only live devices by default; include_inactive shows all; overview follows", async () => {
    await setup();
    expect((await admin("GET", "/devices?active=all")).body.total).toBe(1);
    expect((await admin("GET", "/devices?active=all&include_inactive=1")).body.total).toBe(2);
    expect((await admin("GET", "/stats/overview")).body.devices.total).toBe(1);
  });
  it("removes revoked device records only, never the license or active devices; idempotent", async () => {
    const { a, b } = await setup();
    const devs = (await admin("GET", "/devices?active=all&include_inactive=1")).body.devices;
    const dA = devs.find((d: any) => d.license_id === a.id).id, dB = devs.find((d: any) => d.license_id === b.id).id;
    expect((await admin("DELETE", `/devices/${dA}?confirm=true`)).body).toEqual({ removed: 0, skipped_active: 1, not_found: 0 });
    expect((await admin("POST", "/devices/remove-inactive", { dry_run: true })).body.would_remove).toBe(1);
    expect((await admin("POST", "/devices/remove-inactive", {})).status).toBe(400);
    expect((await admin("POST", "/devices/remove-inactive", { confirm: true })).body.removed).toBe(1);
    expect((await admin("DELETE", `/devices/${dB}?confirm=true`)).body.not_found).toBe(1);
    expect(await count("devices", b.id)).toBe(0);
    expect(await count("devices", a.id)).toBe(1);
    expect((await admin("GET", `/licenses/${b.id}`)).status).toBe(200);
  });
});
