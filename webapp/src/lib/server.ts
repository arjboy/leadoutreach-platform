// Server-only helpers for route handlers. Everything runs AS THE USER (their JWT + RLS); there is no service key.
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import { NextResponse } from "next/server";

export interface Ctx { sb: SupabaseClient; userId: string }

export class HttpError extends Error {
  constructor(public status: number, message: string, public code?: string) { super(message); }
}

/** Verifies the bearer token, builds a user-scoped client, and enforces the single-device rule. */
export async function authed(req: Request): Promise<Ctx> {
  const token = (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "");
  if (!token) throw new HttpError(401, "Not signed in", "unauthenticated");
  const sb = createClient(process.env.NEXT_PUBLIC_SUPABASE_URL!, process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY!, {
    global: { headers: { Authorization: `Bearer ${token}` } },
    auth: { persistSession: false, autoRefreshToken: false },
  });
  const { data: u, error } = await sb.auth.getUser(token);
  if (error || !u.user) throw new HttpError(401, "Session expired", "unauthenticated");
  const { data: active, error: e2 } = await sb.rpc("lo_is_active");
  if (e2) throw new HttpError(500, e2.message);
  if (!active) throw new HttpError(401, "You signed in on another device. This session has been ended.", "other_device");
  return { sb, userId: u.user.id };
}

export function handle(fn: (req: Request, ctx: Ctx) => Promise<unknown>) {
  return async (req: Request) => {
    try {
      const ctx = await authed(req);
      return NextResponse.json(await fn(req, ctx));
    } catch (e) {
      if (e instanceof HttpError) return NextResponse.json({ error: e.message, code: e.code }, { status: e.status });
      return NextResponse.json({ error: e instanceof Error ? e.message : "Server error" }, { status: 500 });
    }
  };
}

// --- secrets at rest (AES-256-GCM, key derived from APP_SECRET) ---------------------------------------------
function key(): Buffer {
  const s = process.env.APP_SECRET;
  if (!s || s.length < 16) throw new HttpError(500, "APP_SECRET is not configured on the server");
  return createHash("sha256").update(s).digest();
}
export function encrypt(plain: string): string {
  const iv = randomBytes(12);
  const c = createCipheriv("aes-256-gcm", key(), iv);
  const ct = Buffer.concat([c.update(plain, "utf8"), c.final()]);
  return [iv, c.getAuthTag(), ct].map((b) => b.toString("base64")).join(".");
}
export function decrypt(blob: string): string {
  const [iv, tag, ct] = blob.split(".").map((p) => Buffer.from(p, "base64"));
  const d = createDecipheriv("aes-256-gcm", key(), iv);
  d.setAuthTag(tag);
  return Buffer.concat([d.update(ct), d.final()]).toString("utf8");
}

export async function getSettings(ctx: Ctx): Promise<Record<string, string>> {
  const { data } = await ctx.sb.from("lo_settings").select("key,value");
  return Object.fromEntries((data || []).map((r: { key: string; value: string }) => [r.key, r.value]));
}
