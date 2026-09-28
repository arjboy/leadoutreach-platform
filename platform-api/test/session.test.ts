import { beforeEach, describe, expect, it } from "vitest";
import { call, get, post, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

function cookieFrom(headers: Headers): string {
  const raw = headers.get("set-cookie") || "";
  return raw.split(";")[0];
}

describe("/api/auth/me", () => {
  it("requires a session", async () => {
    const r = await get("/api/auth/me");
    expect(r.status).toBe(401);
  });

  it("returns the current user and their workspaces when a valid session cookie is sent", async () => {
    const signup = await post("/api/auth/signup", { email: "me@example.com", password: "correcthorse123" });
    const cookie = cookieFrom(signup.headers);
    const r = await get("/api/auth/me", { cookie });
    expect(r.status).toBe(200);
    expect(r.body.user.email).toBe("me@example.com");
    expect(r.body.workspaces).toHaveLength(1);
  });

  it("rejects a garbage cookie value", async () => {
    const r = await get("/api/auth/me", { cookie: "lo_session=not-a-real-token" });
    expect(r.status).toBe(401);
  });
});

describe("logout", () => {
  it("clears the session so a subsequent /me is 401", async () => {
    const signup = await post("/api/auth/signup", { email: "out@example.com", password: "correcthorse123" });
    const cookie = cookieFrom(signup.headers);

    expect((await get("/api/auth/me", { cookie })).status).toBe(200);

    const logout = await post("/api/auth/logout", undefined, { cookie });
    expect(logout.status).toBe(204);
    expect(logout.headers.get("set-cookie")).toMatch(/^lo_session=;.*Max-Age=0/);

    expect((await get("/api/auth/me", { cookie })).status).toBe(401);
  });

  it("is idempotent -- logging out twice (or with no session) still succeeds", async () => {
    const r1 = await post("/api/auth/logout", undefined);
    expect(r1.status).toBe(204);
    const r2 = await post("/api/auth/logout", undefined, { cookie: "lo_session=nonexistent" });
    expect(r2.status).toBe(204);
  });
});
