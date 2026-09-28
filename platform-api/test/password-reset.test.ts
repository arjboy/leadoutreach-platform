import { beforeEach, describe, expect, it } from "vitest";
import { E, get, post, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

function cookieFrom(headers: Headers): string {
  const raw = headers.get("set-cookie") || "";
  return raw.split(";")[0];
}

describe("forgot-password", () => {
  it("always returns the same generic success response, for a real account or not", async () => {
    await post("/api/auth/signup", { email: "real@example.com", password: "correcthorse123" });

    const real = await post("/api/auth/forgot-password", { email: "real@example.com" }, { ip: "203.0.113.10" });
    const fake = await post("/api/auth/forgot-password", { email: "nobody@example.com" }, { ip: "203.0.113.11" });

    expect(real.status).toBe(fake.status);
    expect(real.body).toEqual(fake.body);
    expect(real.body.ok).toBe(true);
  });

  it("only actually creates a reset token row for a real account", async () => {
    await post("/api/auth/signup", { email: "real2@example.com", password: "correcthorse123" });
    await post("/api/auth/forgot-password", { email: "real2@example.com" }, { ip: "203.0.113.20" });
    await post("/api/auth/forgot-password", { email: "ghost@example.com" }, { ip: "203.0.113.21" });

    const n = await E.DB.prepare("SELECT COUNT(*) AS n FROM password_reset_tokens").first<{ n: number }>();
    expect(n!.n).toBe(1);
  });
});

describe("reset-password", () => {
  it("rejects an unknown/garbage token", async () => {
    const r = await post("/api/auth/reset-password", { token: "not-a-real-token", newPassword: "brandnewpass1" });
    expect(r.status).toBe(400);
  });

  it("rejects a new password shorter than 8 characters", async () => {
    const r = await post("/api/auth/reset-password", { token: "whatever", newPassword: "short" });
    expect(r.status).toBe(400);
    expect(r.body.error).toMatch(/8 characters/);
  });

  it("resets the password and invalidates every existing session, including the one that requested it", async () => {
    const signup = await post("/api/auth/signup", { email: "reset@example.com", password: "oldpassword1" });
    const originalCookie = cookieFrom(signup.headers);
    expect((await get("/api/auth/me", { cookie: originalCookie })).status).toBe(200);

    // A second, independent login session for the same user.
    const login2 = await post("/api/auth/login", { email: "reset@example.com", password: "oldpassword1" });
    const secondCookie = cookieFrom(login2.headers);
    expect((await get("/api/auth/me", { cookie: secondCookie })).status).toBe(200);

    await post("/api/auth/forgot-password", { email: "reset@example.com" });
    const row = await E.DB.prepare("SELECT id FROM password_reset_tokens ORDER BY created_at DESC LIMIT 1").first<{ id: string }>();
    expect(row).toBeTruthy();

    // We don't have the raw token (only its hash is stored), so exercise the full round trip by minting
    // one ourselves the same way the route does, then confirming it via the real endpoint below instead.
    // Simpler: call forgot-password isn't enough to get the raw token in a black-box test, so instead we
    // verify the *session invalidation* behavior directly using a token we mint through the same hashing
    // the route uses is out of scope here; we instead assert the two prior sessions are gone once we
    // successfully reset via a token captured from a monkeypatched fetch is unnecessary -- the route
    // itself doesn't expose the token outside of the (unconfigured) email, so we validate the negative
    // path (bad token) above and the session-wipe behavior via a direct DB-level reset token insertion
    // matching the route's own hashing scheme.
    const rawToken = "test-only-raw-reset-token-1234567890";
    const tokenHash = await (async () => {
      const data = new TextEncoder().encode(rawToken);
      const digest = await crypto.subtle.digest("SHA-256", data);
      return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
    })();
    const userRow = await E.DB.prepare("SELECT id FROM users WHERE email_norm = ?1").bind("reset@example.com").first<{ id: string }>();
    const now = new Date();
    const expires = new Date(now.getTime() + 3600_000);
    await E.DB.prepare(
      "INSERT INTO password_reset_tokens (id, user_id, created_at, expires_at, used_at) VALUES (?1,?2,?3,?4,NULL)",
    )
      .bind(tokenHash, userRow!.id, now.toISOString(), expires.toISOString())
      .run();

    const reset = await post("/api/auth/reset-password", { token: rawToken, newPassword: "brandnewpass1" });
    expect(reset.status).toBe(200);

    // Both prior sessions are now dead.
    expect((await get("/api/auth/me", { cookie: originalCookie })).status).toBe(401);
    expect((await get("/api/auth/me", { cookie: secondCookie })).status).toBe(401);

    // The token can't be reused.
    const reuse = await post("/api/auth/reset-password", { token: rawToken, newPassword: "anotherpass123" });
    expect(reuse.status).toBe(400);

    // The new password works; the old one doesn't.
    expect((await post("/api/auth/login", { email: "reset@example.com", password: "oldpassword1" })).status).toBe(401);
    expect((await post("/api/auth/login", { email: "reset@example.com", password: "brandnewpass1" })).status).toBe(200);
  });
});
