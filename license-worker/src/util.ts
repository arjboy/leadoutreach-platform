export const PLAN_SECONDS: Record<string, number | null> = {
  week: 7 * 86400,
  year: 365 * 86400,
  lifetime: null,
};

export const CUSTOM_MIN_SECONDS = 3600; // 1 hour
export const CUSTOM_MAX_SECONDS = 3650 * 86400; // 10 years

/** Term in seconds for a license (null = never expires). */
export function termSeconds(lic: { plan: string; term_seconds?: number | null }): number | null {
  if (lic.plan === "custom") return lic.term_seconds ?? null;
  return PLAN_SECONDS[lic.plan] ?? null;
}

export const nowSec = () => Math.floor(Date.now() / 1000);

const enc = new TextEncoder();
export const utf8 = (s: string) => enc.encode(s);

export function b64decode(s: string): Uint8Array {
  const bin = atob(s.trim());
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
export function b64encode(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}
export function b64u(b: Uint8Array): string {
  return b64encode(b).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
export function b64uDecode(s: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]*$/.test(s)) throw new Error("bad b64u");
  let t = s.replace(/-/g, "+").replace(/_/g, "/");
  t += "=".repeat((4 - (t.length % 4)) % 4);
  return b64decode(t);
}
export function toHex(b: Uint8Array): string {
  let s = "";
  for (const x of b) s += x.toString(16).padStart(2, "0");
  return s;
}

/** Constant-time equality for two strings (hashes both to fixed length first). */
export async function timingSafeEqualStr(a: string, b: string): Promise<boolean> {
  const [ha, hb] = await Promise.all([
    crypto.subtle.digest("SHA-256", utf8(a)),
    crypto.subtle.digest("SHA-256", utf8(b)),
  ]);
  const x = new Uint8Array(ha);
  const y = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** Constant-time compare of two same-purpose hex strings (no early exit on content). */
export function ctEqual(a: string, b: string): boolean {
  const n = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < n; i++) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

export function randomHex(nBytes: number): string {
  const b = new Uint8Array(nBytes);
  crypto.getRandomValues(b);
  return toHex(b);
}

export function newId(prefix: string): string {
  return `${prefix}_${randomHex(6)}`;
}

/** Dotted-integer version compare. Returns -1/0/1; unparsable parts count as 0. */
export function cmpVersion(a: string, b: string): number {
  const pa = String(a).split(".").map((x) => parseInt(x, 10) || 0);
  const pb = String(b).split(".").map((x) => parseInt(x, 10) || 0);
  const n = Math.max(pa.length, pb.length);
  for (let i = 0; i < n; i++) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d < 0 ? -1 : 1;
  }
  return 0;
}

export const VERSION_RE = /^\d{1,5}(\.\d{1,5}){0,3}$/;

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

const KEY_RE = /(?:LGEN|LOUT)[-\s]?[0-9A-Za-z]{4}(?:[-\s]?[0-9A-Za-z]{4}){3}[-\s]?[0-9A-Za-z]{4}/g;
export function redact(s: string): string {
  return s.replace(KEY_RE, "LOUT-[redacted]");
}

/** Structured log; never includes keys (redacted) or IPs (callers pass hashes only). */
export function log(level: "info" | "warn" | "error", msg: string, fields: Record<string, unknown> = {}) {
  const line = redact(JSON.stringify({ level, msg, ...fields }));
  if (level === "error") console.error(line);
  else console.log(line);
}

export function dayString(ts: number): string {
  return new Date(ts * 1000).toISOString().slice(0, 10);
}

/** Reads a request body as text, refusing (returns null) once it exceeds `max` bytes, without buffering it all. */
export async function readTextCapped(req: Request, max: number): Promise<string | null> {
  const declared = parseInt(req.headers.get("content-length") ?? "0", 10);
  if (declared > max) return null;
  if (!req.body) return "";
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let n = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) {
      try {
        await reader.cancel();
      } catch {}
      return null;
    }
    chunks.push(value);
  }
  const all = new Uint8Array(n);
  let o = 0;
  for (const c of chunks) {
    all.set(c, o);
    o += c.byteLength;
  }
  return new TextDecoder().decode(all);
}
