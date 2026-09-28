// Small primitives shared across platform-api. Deliberately reimplemented rather than imported from the
// sibling license-worker project (separate deployable, no cross-project imports) -- same small utility set
// as license-worker's src/util.ts, trimmed to what this project actually needs.

export const nowSec = () => Math.floor(Date.now() / 1000);

const enc = new TextEncoder();
export const utf8 = (s: string) => enc.encode(s);

export function toHex(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += x.toString(16).padStart(2, "0");
  return s;
}

export function randomBytes(n: number): Uint8Array {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b;
}

export function randomHex(nBytes: number): string {
  return toHex(randomBytes(nBytes));
}

export function newId(prefix: string): string {
  return `${prefix}_${randomHex(12)}`;
}

/** Raw bytes -> unpadded base64url. Used for session tokens and one-time verification/reset tokens. */
export function base64urlEncode(bytes: Uint8Array): string {
  let s = "";
  for (const x of bytes) s += String.fromCharCode(x);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function base64urlDecode(s: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]*$/.test(s)) throw new Error("bad base64url");
  let t = s.replace(/-/g, "+").replace(/_/g, "/");
  t += "=".repeat((4 - (t.length % 4)) % 4);
  const bin = atob(t);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export async function sha256Hex(input: string | Uint8Array): Promise<string> {
  const data = typeof input === "string" ? utf8(input) : input;
  const digest = await crypto.subtle.digest("SHA-256", data as BufferSource);
  return toHex(new Uint8Array(digest));
}

/** Constant-time equality for two strings (hashes both to fixed length first, same idea as
 * license-worker's timingSafeEqualStr: never early-exits based on input content). */
export async function timingSafeEqualStr(a: string, b: string): Promise<boolean> {
  const [ha, hb] = await Promise.all([
    crypto.subtle.digest("SHA-256", utf8(a) as BufferSource),
    crypto.subtle.digest("SHA-256", utf8(b) as BufferSource),
  ]);
  const x = new Uint8Array(ha);
  const y = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** Constant-time compare of two same-purpose byte arrays (no early exit, folds length diff in too). */
export function timingSafeEqualBytes(a: Uint8Array, b: Uint8Array): boolean {
  const n = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < n; i++) diff |= (a[i] ?? 0) ^ (b[i] ?? 0);
  return diff === 0;
}

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "x-content-type-options": "nosniff",
      ...headers,
    },
  });
}

/** Structured log; never pass raw passwords, raw session/verification/reset tokens, or raw IPs -- callers
 * pass hashed/truncated forms only. */
export function log(level: "info" | "warn" | "error", msg: string, fields: Record<string, unknown> = {}) {
  const line = JSON.stringify({ level, msg, ...fields });
  if (level === "error") console.error(line);
  else console.log(line);
}
