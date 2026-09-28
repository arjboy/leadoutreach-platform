import { beforeEach, describe, expect, it } from "vitest";
import { E, post, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

function cookieFrom(headers: Headers): string {
  const raw = headers.get("set-cookie") || "";
  return raw.split(";")[0];
}

describe("verify-email/request", () => {
  it("requires a session", async () => {
    const r = await post("/api/auth/verify-email/request", undefined);
    expect(r.status).toBe(401);
  });

  it("honestly reports it couldn't send when the email provider isn't configured (true in tests, on purpose)", async () => {
    const signup = await post("/api/auth/signup", { email: "verify@example.com", password: "correcthorse123" });
    const cookie = cookieFrom(signup.headers);
    const r = await post("/api/auth/verify-email/request", undefined, { cookie });
    expect(r.status).toBe(200);
    expect(r.body).toEqual({ sent: false, reason: "email_not_configured" });
  });

  it("still creates a hashed token row even though no email goes out", async () => {
    const signup = await post("/api/auth/signup", { email: "tokrow@example.com", password: "correcthorse123" });
    const cookie = cookieFrom(signup.headers);
    await post("/api/auth/verify-email/request", undefined, { cookie });
    const n = await E.DB.prepare("SELECT COUNT(*) AS n FROM email_verification_tokens").first<{ n: number }>();
    expect(n!.n).toBe(1);
  });
});

describe("verify-email/confirm", () => {
  it("rejects an unknown token", async () => {
    const r = await post("/api/auth/verify-email/confirm", { token: "not-a-real-token" });
    expect(r.status).toBe(400);
  });

  it("marks the user verified for a valid, unexpired token", async () => {
    const signup = await post("/api/auth/signup", { email: "confirm@example.com", password: "correcthorse123" });
    const userId = signup.body.user.id;

    const rawToken = "test-only-raw-verify-token-abcdef";
    const tokenHash = await (async () => {
      const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(rawToken));
      return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
    })();
    const now = new Date();
    const expires = new Date(now.getTime() + 3600_000);
    await E.DB.prepare(
      "INSERT INTO email_verification_tokens (id, user_id, created_at, expires_at, used_at) VALUES (?1,?2,?3,?4,NULL)",
    )
      .bind(tokenHash, userId, now.toISOString(), expires.toISOString())
      .run();

    const r = await post("/api/auth/verify-email/confirm", { token: rawToken });
    expect(r.status).toBe(200);

    const userRow = await E.DB.prepare("SELECT email_verified FROM users WHERE id = ?1").bind(userId).first<{ email_verified: number }>();
    expect(userRow!.email_verified).toBe(1);

    const reuse = await post("/api/auth/verify-email/confirm", { token: rawToken });
    expect(reuse.status).toBe(400);
  });
});
