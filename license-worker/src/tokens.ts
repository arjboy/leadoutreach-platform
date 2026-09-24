import { b64decode, b64encode, b64u, b64uDecode, utf8 } from "./util";

export const TOKEN_PREFIX = "LGT1";
const PKCS8_ED25519_PREFIX = new Uint8Array([
  0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x04, 0x22, 0x04, 0x20,
]);

const keyCache = new Map<string, { priv: CryptoKey; pubB64: string; pub: CryptoKey }>();

async function material(seedB64: string) {
  const hit = keyCache.get(seedB64);
  if (hit) return hit;
  const seed = b64decode(seedB64);
  if (seed.length !== 32) throw new Error("SIGNING_PRIVATE_KEY must be 32 bytes (base64)");
  const pkcs8 = new Uint8Array(PKCS8_ED25519_PREFIX.length + 32);
  pkcs8.set(PKCS8_ED25519_PREFIX);
  pkcs8.set(seed, PKCS8_ED25519_PREFIX.length);
  const priv = await crypto.subtle.importKey("pkcs8", pkcs8, { name: "Ed25519" }, true, ["sign"]);
  const jwk = (await crypto.subtle.exportKey("jwk", priv)) as JsonWebKey;
  const raw = b64uDecode(jwk.x as string);
  const pub = await crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
  const m = { priv, pub, pubB64: b64encode(raw) };
  keyCache.set(seedB64, m);
  return m;
}

export async function publicKeyB64(seedB64: string): Promise<string> {
  return (await material(seedB64)).pubB64;
}

/** JSON with sorted keys and no whitespace (matches the Python reference serialization). */
export function canonicalJson(v: unknown): string {
  if (Array.isArray(v)) return "[" + v.map(canonicalJson).join(",") + "]";
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return (
      "{" +
      Object.keys(o)
        .sort()
        .filter((k) => o[k] !== undefined)
        .map((k) => JSON.stringify(k) + ":" + canonicalJson(o[k]))
        .join(",") +
      "}"
    );
  }
  return JSON.stringify(v);
}

export async function signToken(seedB64: string, payload: Record<string, unknown>): Promise<string> {
  const body = b64u(utf8(canonicalJson(payload)));
  const { priv } = await material(seedB64);
  const sig = new Uint8Array(await crypto.subtle.sign("Ed25519", priv, utf8(`${TOKEN_PREFIX}.${body}`)));
  return `${TOKEN_PREFIX}.${body}.${b64u(sig)}`;
}

/** Verify the server's own signature (expiry is judged by the caller). */
export async function verifyToken(seedB64: string, token: unknown): Promise<Record<string, any> | null> {
  try {
    if (typeof token !== "string" || token.length > 4096) return null;
    const parts = token.split(".");
    if (parts.length !== 3 || parts[0] !== TOKEN_PREFIX) return null;
    const { pub } = await material(seedB64);
    const ok = await crypto.subtle.verify("Ed25519", pub, b64uDecode(parts[2]), utf8(`${parts[0]}.${parts[1]}`));
    if (!ok) return null;
    return JSON.parse(new TextDecoder().decode(b64uDecode(parts[1])));
  } catch {
    return null;
  }
}
