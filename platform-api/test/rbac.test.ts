import { beforeEach, describe, expect, it } from "vitest";
import { get, makeAdmin, resetDb, signupAndGetCookie } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

const BOOTSTRAP_TOKEN = "test-bootstrap-secret"; // matches BOOTSTRAP_ADMIN_TOKEN in vitest.config.ts

describe("requireAdmin", () => {
  it("401s when there is no session at all", async () => {
    const r = await get("/api/admin/features");
    expect(r.status).toBe(401);
    expect(r.body.error).toBeTruthy();
  });

  it("403s a logged-in user who is not admin/super_admin", async () => {
    const { cookie } = await signupAndGetCookie("plainuser@example.com");
    const r = await get("/api/admin/features", { cookie });
    expect(r.status).toBe(403);
  });

  it("lets an 'admin' role through", async () => {
    const { cookie, body } = await signupAndGetCookie("admin1@example.com");
    await makeAdmin(body.user.id, "admin");
    const r = await get("/api/admin/features", { cookie });
    expect(r.status).toBe(200);
  });

  it("lets a 'super_admin' role through", async () => {
    const { cookie, body } = await signupAndGetCookie("admin2@example.com");
    await makeAdmin(body.user.id, "super_admin");
    const r = await get("/api/admin/features", { cookie });
    expect(r.status).toBe(200);
  });
});

describe("bootstrap admin promotion", () => {
  it("promotes the first logged-in requester to super_admin when the correct bootstrap token is presented and no admin exists yet", async () => {
    const { cookie, body } = await signupAndGetCookie("bootstrap1@example.com");

    // Without the token, a brand-new user is still a plain 'user' -> 403.
    expect((await get("/api/admin/features", { cookie })).status).toBe(403);

    const r = await get("/api/admin/features", {
      cookie,
      headers: { "x-bootstrap-admin-token": BOOTSTRAP_TOKEN },
    });
    expect(r.status).toBe(200);

    // The promotion stuck -- subsequent requests succeed with no token at all.
    const r2 = await get("/api/admin/features", { cookie });
    expect(r2.status).toBe(200);
  });

  it("requires the session to belong to a logged-in user even during bootstrap (401, not silently ignored)", async () => {
    const r = await get("/api/admin/features", { headers: { "x-bootstrap-admin-token": BOOTSTRAP_TOKEN } });
    expect(r.status).toBe(401);
  });

  it("rejects an incorrect bootstrap token while no admin exists yet", async () => {
    const { cookie } = await signupAndGetCookie("bootstrap2@example.com");
    const r = await get("/api/admin/features", { cookie, headers: { "x-bootstrap-admin-token": "totally-wrong" } });
    expect(r.status).toBe(403);
  });

  it("is dead once any admin exists -- a second bootstrap attempt with the CORRECT token is rejected", async () => {
    const first = await signupAndGetCookie("bootstrap3@example.com");
    const bootstrapped = await get("/api/admin/features", {
      cookie: first.cookie,
      headers: { "x-bootstrap-admin-token": BOOTSTRAP_TOKEN },
    });
    expect(bootstrapped.status).toBe(200);

    const second = await signupAndGetCookie("bootstrap4@example.com");
    const r = await get("/api/admin/features", {
      cookie: second.cookie,
      headers: { "x-bootstrap-admin-token": BOOTSTRAP_TOKEN },
    });
    expect(r.status).toBe(403);

    // And the second user was NOT promoted.
    expect((await get("/api/admin/features", { cookie: second.cookie })).status).toBe(403);
  });
});
