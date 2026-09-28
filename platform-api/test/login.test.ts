import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as password from "../src/password";
import { E, post, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
  await post("/api/auth/signup", { email: "user@example.com", password: "correcthorse123", name: "User" });
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe("login", () => {
  it("succeeds with the correct password and returns the user's workspaces", async () => {
    const r = await post("/api/auth/login", { email: "USER@example.com", password: "correcthorse123" });
    expect(r.status).toBe(200);
    expect(r.body.user.email).toBe("user@example.com");
    expect(r.body.workspaces).toHaveLength(1);
    expect(r.headers.get("set-cookie")).toMatch(/^lo_session=/);
  });

  it("fails with the wrong password using a generic error", async () => {
    const r = await post("/api/auth/login", { email: "user@example.com", password: "wrongpassword" });
    expect(r.status).toBe(401);
    expect(r.body.error).toBe("Invalid email or password");
    expect(r.headers.get("set-cookie")).toBeNull();
  });

  it("fails for a nonexistent email with the exact same generic error", async () => {
    const r = await post("/api/auth/login", { email: "nobody@example.com", password: "whatever123" });
    expect(r.status).toBe(401);
    expect(r.body.error).toBe("Invalid email or password");
  });

  it("still invokes verifyPassword when the email doesn't exist (no shortcut that would leak timing)", async () => {
    const spy = vi.spyOn(password, "verifyPassword");
    await post("/api/auth/login", { email: "definitely-nobody@example.com", password: "whatever123" });
    expect(spy).toHaveBeenCalledTimes(1);
  });

  it("invokes verifyPassword the same number of times for wrong-password as for nonexistent-email", async () => {
    const spy = vi.spyOn(password, "verifyPassword");
    await post("/api/auth/login", { email: "user@example.com", password: "wrongpassword" });
    await post("/api/auth/login", { email: "nobody-at-all@example.com", password: "wrongpassword" });
    expect(spy).toHaveBeenCalledTimes(2);
  });

  it("records every attempt (success and failure) in login_attempts", async () => {
    await post("/api/auth/login", { email: "user@example.com", password: "wrongpassword" });
    await post("/api/auth/login", { email: "user@example.com", password: "correcthorse123" });
    const rows = await E.DB.prepare("SELECT ok FROM login_attempts WHERE email_norm = ?1 ORDER BY id ASC")
      .bind("user@example.com")
      .all();
    expect(rows.results.map((r: any) => r.ok)).toEqual([0, 1]);
  });

  it("is rate limited by email after 10 attempts/hour, independent of IP", async () => {
    for (let i = 0; i < 10; i++) {
      const r = await post(
        "/api/auth/login",
        { email: "user@example.com", password: "wrongpassword" },
        { ip: `203.0.113.${i + 1}` },
      );
      expect(r.status).toBe(401);
    }
    const blocked = await post(
      "/api/auth/login",
      { email: "user@example.com", password: "correcthorse123" },
      { ip: "203.0.113.99" },
    );
    expect(blocked.status).toBe(429);
  });

  it("is rate limited by IP after 10 attempts/hour, independent of email", async () => {
    for (let i = 0; i < 10; i++) {
      const r = await post(
        "/api/auth/login",
        { email: `victim${i}@example.com`, password: "wrongpassword" },
        { ip: "203.0.113.50" },
      );
      expect(r.status).toBe(401);
    }
    const blocked = await post(
      "/api/auth/login",
      { email: "yet-another@example.com", password: "wrongpassword" },
      { ip: "203.0.113.50" },
    );
    expect(blocked.status).toBe(429);
  });
});
