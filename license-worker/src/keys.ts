import { b64decode, toHex, utf8 } from "./util";

export const ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
export const PREFIX = "LOUT"; // prefix of newly generated keys
export const ACCEPTED_PREFIXES = ["LOUT", "LGEN"]; // LGEN keys were issued before the rename and stay valid
const BODY_LEN = 16;
const CHK_LEN = 4;
const MAP: Record<string, string> = { O: "0", I: "1", L: "1" };
const SEPARATORS = "- \t\r\n";

export async function checksum(body: string): Promise<string> {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8("lgen-key-v1:" + body)));
  const n = ((h[0] << 24) | (h[1] << 16) | (h[2] << 8) | h[3]) >>> 0;
  let out = "";
  for (let i = 0; i < CHK_LEN; i++) out += ALPHABET[(n >>> (5 * i)) & 31];
  return out;
}

function format(body: string, chk: string, prefix = PREFIX): string {
  const g: string[] = [];
  for (let i = 0; i < BODY_LEN; i += 4) g.push(body.slice(i, i + 4));
  return [prefix, ...g, chk].join("-");
}

export async function generateKey(): Promise<string> {
  const bytes = new Uint8Array(BODY_LEN);
  crypto.getRandomValues(bytes);
  let body = "";
  for (const b of bytes) body += ALPHABET[b & 31]; // 256 % 32 == 0 -> unbiased
  return format(body, await checksum(body));
}

/** Canonical key, or null when format/checksum invalid. */
export async function normalizeKey(raw: unknown): Promise<string | null> {
  if (typeof raw !== "string" || raw.length > 64) return null;
  let s = "";
  for (const ch of raw.toUpperCase()) if (!SEPARATORS.includes(ch)) s += ch;
  const prefix = ACCEPTED_PREFIXES.find((p) => s.startsWith(p));
  if (!prefix) return null;
  let rest = "";
  for (const ch of s.slice(prefix.length)) rest += MAP[ch] ?? ch;
  if (rest.length !== BODY_LEN + CHK_LEN) return null;
  for (const ch of rest) if (!ALPHABET.includes(ch)) return null;
  const body = rest.slice(0, BODY_LEN);
  const chk = rest.slice(BODY_LEN);
  const want = await checksum(body);
  let diff = 0;
  for (let i = 0; i < CHK_LEN; i++) diff |= want.charCodeAt(i) ^ chk.charCodeAt(i);
  return diff === 0 ? format(body, chk, prefix) : null;
}

export async function hashKey(canonical: string, secretB64: string): Promise<string> {
  const k = await crypto.subtle.importKey(
    "raw",
    b64decode(secretB64),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  return toHex(new Uint8Array(await crypto.subtle.sign("HMAC", k, utf8(canonical))));
}

/** Truncated keyed hash for log correlation and rate-limit buckets (never the raw value). */
export async function shortHash(value: string, secretB64: string, label = "ip"): Promise<string> {
  return (await hashKey(label + ":" + value, secretB64)).slice(0, 16);
}
