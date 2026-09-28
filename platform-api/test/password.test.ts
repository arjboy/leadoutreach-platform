import { describe, expect, it } from "vitest";
import { getDummyHash, hashPassword, verifyPassword } from "../src/password";

describe("password hashing", () => {
  it("round-trips: a hash verifies against the password that produced it", async () => {
    const hash = await hashPassword("correct horse battery staple");
    expect(await verifyPassword("correct horse battery staple", hash)).toBe(true);
  });

  it("rejects the wrong password", async () => {
    const hash = await hashPassword("correct horse battery staple");
    expect(await verifyPassword("wrong password", hash)).toBe(false);
  });

  it("produces a different hash (different salt) for the same password each time", async () => {
    const a = await hashPassword("same-password-123");
    const b = await hashPassword("same-password-123");
    expect(a).not.toBe(b);
    expect(await verifyPassword("same-password-123", a)).toBe(true);
    expect(await verifyPassword("same-password-123", b)).toBe(true);
  });

  it("encodes as pbkdf2$100000$<salt>$<hash>", async () => {
    const hash = await hashPassword("whatever-password");
    const parts = hash.split("$");
    expect(parts[0]).toBe("pbkdf2");
    expect(parts[1]).toBe("100000");
    expect(parts[2].length).toBeGreaterThan(0);
    expect(parts[3].length).toBeGreaterThan(0);
  });

  // Regression guard: the real Cloudflare Workers production runtime rejects any crypto.subtle PBKDF2 call
  // above 100,000 iterations ("NotSupportedError"), but Miniflare/vitest-pool-workers do NOT enforce this,
  // so a bump back toward OWASP's 210,000 recommendation would pass every test here while 500-ing in
  // production. This test only catches an accidental *raise*; there is no automated check against the
  // live platform limit -- verify manually against a real deployment if this ever changes again.
  it("never exceeds the real Workers platform's PBKDF2 iteration ceiling (100,000)", async () => {
    const hash = await hashPassword("whatever-password");
    const iterations = parseInt(hash.split("$")[1], 10);
    expect(iterations).toBeLessThanOrEqual(100_000);
  });

  it("never throws on malformed stored values, and returns false", async () => {
    const malformed = ["", "not-a-hash", "pbkdf2$abc$x$y", "pbkdf2$210000$$", "bcrypt$10$salt$hash", "pbkdf2$210000$x"];
    for (const stored of malformed) {
      await expect(verifyPassword("anything", stored)).resolves.toBe(false);
    }
  });

  it("getDummyHash returns a validly-formatted, stable hash usable by verifyPassword", async () => {
    const dummy = await getDummyHash();
    expect(dummy.split("$")[0]).toBe("pbkdf2");
    expect(await verifyPassword("literally anything", dummy)).toBe(false);
    expect(await getDummyHash()).toBe(dummy); // memoized
  });
});
