import { beforeEach, describe, expect, it } from "vitest";
import { call, resetDb } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

describe("method restrictions", () => {
  it("state-changing routes are not reachable via GET", async () => {
    for (const path of [
      "/api/auth/signup",
      "/api/auth/login",
      "/api/auth/logout",
      "/api/auth/verify-email/request",
      "/api/auth/verify-email/confirm",
      "/api/auth/forgot-password",
      "/api/auth/reset-password",
    ]) {
      const r = await call(path, { method: "GET" });
      expect(r.status).not.toBe(200);
      expect([404, 405]).toContain(r.status);
    }
  });

  it("/me is not reachable via POST", async () => {
    const r = await call("/api/auth/me", { method: "POST" });
    expect([404, 405]).toContain(r.status);
  });
});

describe("CORS", () => {
  it("reflects the configured WEB_ORIGIN with credentials allowed", async () => {
    const r = await call("/api/auth/me", { method: "GET", origin: "https://web.example.test" });
    expect(r.headers.get("access-control-allow-origin")).toBe("https://web.example.test");
    expect(r.headers.get("access-control-allow-credentials")).toBe("true");
  });

  it("does not reflect an untrusted origin", async () => {
    const r = await call("/api/auth/me", { method: "GET", origin: "https://evil.example" });
    expect(r.headers.get("access-control-allow-origin")).toBeNull();
  });
});
