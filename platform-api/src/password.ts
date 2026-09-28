// PBKDF2 password hashing via Web Crypto (crypto.subtle) -- no npm dependency, since bcrypt/argon2/scrypt
// packages need native bindings the Workers runtime doesn't have.
import { base64urlDecode, base64urlEncode, timingSafeEqualBytes } from "./util";

// OWASP 2023 recommends 210,000 for PBKDF2-SHA256, but the real Cloudflare Workers production runtime
// rejects any crypto.subtle PBKDF2 call above 100,000 iterations ("NotSupportedError: iteration counts
// above 100000 are not supported") -- Miniflare/vitest-pool-workers do NOT enforce this limit, so it only
// surfaces against the real platform. 100,000 is the platform ceiling and what we use.
const ITERATIONS = 100_000;
const SALT_BYTES = 16;
const KEY_BYTES = 32;
const ALGO_TAG = "pbkdf2";

async function deriveBits(password: string, salt: Uint8Array, iterations: number): Promise<Uint8Array> {
  const keyMaterial = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, [
    "deriveBits",
  ]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", salt: salt as BufferSource, iterations, hash: "SHA-256" },
    keyMaterial,
    KEY_BYTES * 8,
  );
  return new Uint8Array(bits);
}

/** "pbkdf2$210000$<salt_b64u>$<hash_b64u>". Callers must reject passwords < 8 chars themselves; this
 * function hashes whatever it's given. */
export async function hashPassword(password: string): Promise<string> {
  const salt = crypto.getRandomValues(new Uint8Array(SALT_BYTES));
  const derived = await deriveBits(password, salt, ITERATIONS);
  return `${ALGO_TAG}$${ITERATIONS}$${base64urlEncode(salt)}$${base64urlEncode(derived)}`;
}

/** Constant-time on the comparison; never throws, and returns false (not an exception) for any `stored`
 * value that doesn't parse as the expected format. A malformed `stored` short-circuits before the PBKDF2
 * work, so callers on a real login path should always call this against a real or dummy hash of the
 * expected shape (see routes/auth.ts's use of getDummyHash) so "no such user" and "wrong password" take
 * the same amount of work. */
export async function verifyPassword(password: string, stored: string): Promise<boolean> {
  try {
    const parts = stored.split("$");
    if (parts.length !== 4 || parts[0] !== ALGO_TAG) return false;
    const iterations = parseInt(parts[1], 10);
    if (!Number.isFinite(iterations) || iterations <= 0 || iterations > 10_000_000) return false;
    const salt = base64urlDecode(parts[2]);
    const expected = base64urlDecode(parts[3]);
    if (salt.length === 0 || expected.length === 0) return false;
    const actual = await deriveBits(password, salt, iterations);
    return timingSafeEqualBytes(actual, expected);
  } catch {
    return false;
  }
}

// A fixed, validly-formatted hash used only so login can run verifyPassword against *something* when no
// account matches the submitted email -- keeps the "no such user" and "wrong password" code paths doing
// the same PBKDF2 work, so response time doesn't reveal account existence. Computed once per isolate.
let dummyHashPromise: Promise<string> | null = null;
export function getDummyHash(): Promise<string> {
  if (!dummyHashPromise) {
    dummyHashPromise = (async () => {
      const fixedSalt = new Uint8Array(SALT_BYTES); // deterministic; never used for a real account
      const derived = await deriveBits("timing-parity-dummy-password", fixedSalt, ITERATIONS);
      return `${ALGO_TAG}$${ITERATIONS}$${base64urlEncode(fixedSalt)}$${base64urlEncode(derived)}`;
    })();
  }
  return dummyHashPromise;
}
