import { beforeEach, describe, expect, it } from "vitest";
import { E, post, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

describe("signup", () => {
  it("creates a user, a workspace, an owner membership, and a session cookie", async () => {
    const r = await post("/api/auth/signup", { email: "New.User@Example.com", password: "correcthorse123", name: "Ada" });
    expect(r.status).toBe(201);
    expect(r.body.user).toMatchObject({ email: "New.User@Example.com", name: "Ada", emailVerified: false });
    expect(r.body.workspace.name).toBe("Ada's workspace");
    expect(r.headers.get("set-cookie")).toMatch(/^lo_session=.+; Path=\/; HttpOnly; Secure; SameSite=Lax/);
    expect(r.body.user.password_hash).toBeUndefined();

    const userRow = await E.DB.prepare("SELECT * FROM users WHERE email_norm = ?1").bind("new.user@example.com").first<any>();
    expect(userRow).toBeTruthy();
    expect(userRow!.password_hash).toBeTruthy();

    const memberRow = await E.DB.prepare(
      "SELECT * FROM workspace_members WHERE workspace_id = ?1 AND user_id = ?2",
    )
      .bind(r.body.workspace.id, r.body.user.id)
      .first<any>();
    expect(memberRow!.role).toBe("owner");

    const sessionCount = await E.DB.prepare("SELECT COUNT(*) AS n FROM sessions WHERE user_id = ?1")
      .bind(r.body.user.id)
      .first<any>();
    expect(sessionCount!.n).toBe(1);
  });

  it("defaults the workspace name to the email's local part when no name is given", async () => {
    const r = await post("/api/auth/signup", { email: "solo@example.com", password: "correcthorse123" });
    expect(r.body.workspace.name).toBe("solo's workspace");
  });

  it("never stores the raw session token in the DB", async () => {
    const r = await post("/api/auth/signup", { email: "tok@example.com", password: "correcthorse123" });
    const cookie = r.headers.get("set-cookie") || "";
    const token = cookie.match(/^lo_session=([^;]+)/)?.[1] ?? "";
    expect(token.length).toBeGreaterThan(0);
    const row = await E.DB.prepare("SELECT id FROM sessions WHERE user_id = ?1").bind(r.body.user.id).first<{ id: string }>();
    expect(row!.id).not.toBe(token);
    expect(row!.id.length).toBe(64); // hex-encoded SHA-256
  });

  it("rejects passwords shorter than 8 characters", async () => {
    const r = await post("/api/auth/signup", { email: "short@example.com", password: "short1" });
    expect(r.status).toBe(400);
    expect(r.body.error).toMatch(/8 characters/);
  });

  it("rejects an implausible email", async () => {
    const r = await post("/api/auth/signup", { email: "not-an-email", password: "correcthorse123" });
    expect(r.status).toBe(400);
  });

  it("returns a generic error for a duplicate email -- never revealing the account already exists", async () => {
    await post("/api/auth/signup", { email: "dupe@example.com", password: "correcthorse123" });
    const r = await post("/api/auth/signup", { email: "Dupe@Example.com", password: "anotherpassword1" });
    expect(r.status).toBe(400);
    expect(r.body.error).not.toMatch(/already|exists|registered|taken/i);
    // Same generic shape (status + { error: string }) as a plain validation failure -- no distinct
    // "this specific account exists" signal.
    const malformed = await post("/api/auth/signup", { email: "not-an-email", password: "correcthorse123" });
    expect(typeof r.body.error).toBe("string");
    expect(typeof malformed.body.error).toBe("string");
    expect(r.status).toBe(malformed.status);
  });

  it("is rate limited by IP after 10 attempts/hour", async () => {
    for (let i = 0; i < 10; i++) {
      const r = await post("/api/auth/signup", { email: `user${i}@example.com`, password: "correcthorse123" }, { ip: "198.51.100.7" });
      expect(r.status).toBe(201);
    }
    const blocked = await post("/api/auth/signup", { email: "user11@example.com", password: "correcthorse123" }, { ip: "198.51.100.7" });
    expect(blocked.status).toBe(429);
  });
});
