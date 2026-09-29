import type { Env } from "./types";
import { base64urlDecode, base64urlEncode, utf8 } from "./util";

/** AES-GCM with a key derived from env.KEY_ENCRYPTION_SECRET. Output "iv.ciphertext" (base64url). */
async function keyFor(env: Env): Promise<CryptoKey> {
  if (!env.KEY_ENCRYPTION_SECRET) throw new Error("KEY_ENCRYPTION_SECRET not configured");
  const raw = await crypto.subtle.digest("SHA-256", utf8(env.KEY_ENCRYPTION_SECRET) as BufferSource);
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

export function encryptionConfigured(env: Env): boolean {
  return !!env.KEY_ENCRYPTION_SECRET;
}

export async function encryptSecret(env: Env, plain: string): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await keyFor(env), utf8(plain) as BufferSource));
  return `${base64urlEncode(iv)}.${base64urlEncode(ct)}`;
}

export async function decryptSecret(env: Env, blob: string): Promise<string> {
  const [iv, ct] = blob.split(".");
  const pt = await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: base64urlDecode(iv) as BufferSource },
    await keyFor(env),
    base64urlDecode(ct) as BufferSource,
  );
  return new TextDecoder().decode(pt);
}
