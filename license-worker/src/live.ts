import { DurableObject } from "cloudflare:workers";
import { announcementApplies } from "./content";
import { shortHash } from "./keys";
import { refreshStatus } from "./public";
import { hit } from "./ratelimit";
import { verifyToken } from "./tokens";
import type { Env, LicenseRow } from "./types";
import { ctEqual, json, log, nowSec } from "./util";

/** Real-time announcement push. One WebSocket per licence, sharded over a few SQLite-backed Durable Objects.
 *  D1 stays the source of truth: /v1/validate still returns every announcement, so a missed push is recovered. */

export const MAX_MSG_BYTES = 256; // the app only ever sends the literal "ping"
export const MSG_LIMIT = 12; // messages per socket per window
export const MSG_WINDOW = 60; // seconds
const DEFAULT_SHARDS = 4;
const DEFAULT_MAX_PER_HUB = 1000;

export interface SocketMeta {
  lic: string;
  plan: string;
  ver: string | null;
  exp: number; // token expiry (epoch s)
  w: number; // rate-limit window start
  n: number; // messages in the window
}

export interface Target {
  plan?: string | null;
  min_version?: string | null;
  max_version?: string | null;
}

/** Pure targeting rule: unexpired socket + plan/version match. */
export function eligible(meta: SocketMeta, t: Target, now: number): boolean {
  if (meta.exp <= now) return false;
  return announcementApplies({ min_version: t.min_version ?? null, max_version: t.max_version ?? null, plan: t.plan ?? null }, meta.plan, meta.ver);
}

const int = (v: string | undefined, d: number) => {
  const n = parseInt(v ?? "", 10);
  return Number.isFinite(n) && n > 0 ? n : d;
};
export const shardCount = (env: Env) => Math.min(64, int(env.LIVE_SHARDS, DEFAULT_SHARDS));

/** FNV-1a: stable, so one licence always lands on the same hub. */
export function shardFor(licenseId: string, shards: number): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < licenseId.length; i++) {
    h ^= licenseId.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h % shards;
}
const hub = (env: Env, n: number) => env.LIVE_HUB.get(env.LIVE_HUB.idFromName("hub-" + n));

export class LiveHub extends DurableObject<Env> {
  constructor(ctx: DurableObjectState, env: Env) {
    super(ctx, env);
    // Answered by the runtime without waking the object: keepalive costs nothing and idle sockets hibernate.
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  async fetch(req: Request): Promise<Response> {
    if (req.headers.get("upgrade")?.toLowerCase() !== "websocket") return new Response("Expected websocket", { status: 426 });
    const lic = req.headers.get("x-lg-license") || "";
    if (!lic) return new Response("Forbidden", { status: 403 });
    const cap = int(this.env.LIVE_MAX_SOCKETS_PER_HUB, DEFAULT_MAX_PER_HUB);
    if (this.ctx.getWebSockets().length >= cap) return new Response("Busy", { status: 503, headers: { "retry-after": "60" } });
    for (const old of this.ctx.getWebSockets("lic:" + lic)) {
      try {
        old.close(4000, "replaced");
      } catch {}
    }
    const pair = new WebSocketPair();
    const client = pair[0];
    const server = pair[1];
    this.ctx.acceptWebSocket(server, ["lic:" + lic]); // hibernation API: no addEventListener, no timers
    const meta: SocketMeta = {
      lic,
      plan: req.headers.get("x-lg-plan") || "",
      ver: req.headers.get("x-lg-ver") || null,
      exp: int(req.headers.get("x-lg-exp") ?? undefined, 0),
      w: nowSec(),
      n: 0,
    };
    server.serializeAttachment(meta);
    server.send(JSON.stringify({ type: "hello" }));
    return new Response(null, { status: 101, webSocket: client });
  }

  // ---- hibernation handlers
  async webSocketMessage(ws: WebSocket, message: string | ArrayBuffer): Promise<void> {
    const size = typeof message === "string" ? message.length : message.byteLength;
    if (size > MAX_MSG_BYTES) return void ws.close(1009, "message too big");
    const meta = ws.deserializeAttachment() as SocketMeta | null;
    if (!meta) return void ws.close(1008, "no session");
    const now = nowSec();
    if (now - meta.w >= MSG_WINDOW) {
      meta.w = now;
      meta.n = 0;
    }
    if (++meta.n > MSG_LIMIT) return void ws.close(1008, "rate limited");
    ws.serializeAttachment(meta);
    // Anything but the literal "ping" (answered by the runtime) is ignored: the server accepts no input.
  }
  async webSocketClose(ws: WebSocket, code: number): Promise<void> {
    try {
      ws.close(code >= 1000 && code < 5000 && code !== 1005 && code !== 1006 ? code : 1000, "bye");
    } catch {}
  }
  async webSocketError(ws: WebSocket): Promise<void> {
    try {
      ws.close(1011, "error");
    } catch {}
  }

  // ---- RPC (called by the Worker)
  async broadcast(msg: Record<string, unknown>, target: Target = {}): Promise<number> {
    const now = nowSec();
    const text = JSON.stringify(msg);
    let sent = 0;
    for (const ws of this.ctx.getWebSockets()) {
      const meta = ws.deserializeAttachment() as SocketMeta | null;
      if (!meta) continue;
      if (meta.exp <= now) {
        try {
          ws.close(4001, "token expired");
        } catch {}
        continue;
      }
      if (!eligible(meta, target, now)) continue;
      try {
        ws.send(text);
        sent++;
      } catch {}
    }
    return sent;
  }
  async closeLicense(licenseId: string, code: number, reason: string): Promise<number> {
    let n = 0;
    for (const ws of this.ctx.getWebSockets("lic:" + licenseId)) {
      try {
        ws.send(JSON.stringify({ type: "refresh" }));
        ws.close(code, reason);
        n++;
      } catch {}
    }
    return n;
  }
  async refreshLicense(licenseId: string): Promise<number> {
    let n = 0;
    for (const ws of this.ctx.getWebSockets("lic:" + licenseId)) {
      try {
        ws.send(JSON.stringify({ type: "refresh" }));
        n++;
      } catch {}
    }
    return n;
  }
  async count(): Promise<number> {
    return this.ctx.getWebSockets().length;
  }
}

// ------------------------------------------------------------------ Worker side

function reject(status: number, code: string, message: string, extra: Record<string, string> = {}): Response {
  return json({ error: { code, message } }, status, extra);
}

/** GET /v1/live (Upgrade: websocket), `Authorization: Bearer <signed license token>`. Nothing else is read from the client. */
export async function handleLive(req: Request, env: Env): Promise<Response> {
  if (req.method !== "GET") return reject(405, "bad_request", "Use GET", { allow: "GET" });
  if (req.headers.get("upgrade")?.toLowerCase() !== "websocket") return reject(426, "upgrade_required", "WebSocket upgrade required", { upgrade: "websocket" });
  const ip = req.headers.get("cf-connecting-ip") || "unknown";
  const wait = await hit(env, "live:" + (await shortHash(ip, env.KEY_HMAC_SECRET, "ip")), 60, int(env.LIVE_CONNECT_PER_MIN, 20));
  if (wait) return reject(429, "rate_limited", "Too many requests", { "retry-after": String(wait) });

  const auth = req.headers.get("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  const payload = token ? await verifyToken(env.SIGNING_PRIVATE_KEY, token) : null;
  if (!payload || typeof payload.license_id !== "string" || payload.license_id.length > 64) {
    return reject(401, "bad_token", "The license token is not valid.");
  }
  const now = nowSec();
  if (typeof payload.token_expires_at !== "number" || payload.token_expires_at <= now) {
    return reject(401, "token_expired", "The license token has expired; refresh the license first.");
  }
  let lic = await env.DB.prepare("SELECT * FROM licenses WHERE id = ?1").bind(payload.license_id).first<LicenseRow>();
  if (!lic) return reject(401, "bad_token", "The license token is not valid.");
  lic = await refreshStatus(env, lic, now);
  if (lic.status === "revoked") return reject(403, "revoked", "This license has been revoked.");
  if (lic.status === "expired") return reject(403, "expired", "This license has expired.");
  if (lic.status !== "active" || !lic.machine_hash || typeof payload.machine_hash !== "string" || !ctEqual(lic.machine_hash, payload.machine_hash)) {
    return reject(403, "machine_mismatch", "This license is not active on this computer.");
  }

  // Fresh headers only: nothing the client sent (x-lg-*) can reach the hub.
  const exp = Math.min(payload.token_expires_at, lic.expires_at ?? payload.token_expires_at);
  const h = new Headers({ upgrade: "websocket", "x-lg-license": lic.id, "x-lg-plan": lic.plan, "x-lg-exp": String(exp) });
  if (lic.app_version) h.set("x-lg-ver", lic.app_version);
  const stub = hub(env, shardFor(lic.id, shardCount(env)));
  return stub.fetch(new Request("https://hub/connect", { headers: h }));
}

/** Push to every eligible connected socket. Best effort: failures never fail the admin request (D1 is the truth). */
export async function broadcastAll(env: Env, msg: Record<string, unknown>, target: Target = {}): Promise<number> {
  if (!env.LIVE_HUB) return 0;
  const jobs: Promise<number>[] = [];
  for (let i = 0; i < shardCount(env); i++) jobs.push(hub(env, i).broadcast(msg, target).catch(() => 0));
  return (await Promise.all(jobs)).reduce((a, b) => a + b, 0);
}

/** Tell one licence's socket to refresh and drop it: used on revoke / reset. */
export async function closeLicenseSocket(env: Env, licenseId: string, reason: string): Promise<void> {
  if (!env.LIVE_HUB) return;
  try {
    await hub(env, shardFor(licenseId, shardCount(env))).closeLicense(licenseId, 4003, reason);
  } catch (e) {
    log("warn", "live close failed", { err: String((e as Error)?.message ?? e) });
  }
}

/** Ask one licence's live socket to re-validate now (entitlement edits). Best effort, does not close the socket. */
export async function refreshLicenseSocket(env: Env, licenseId: string): Promise<number> {
  if (!env.LIVE_HUB) return 0;
  try {
    return await hub(env, shardFor(licenseId, shardCount(env))).refreshLicense(licenseId);
  } catch (e) {
    log("warn", "live refresh failed", { err: String((e as Error)?.message ?? e) });
    return 0;
  }
}

export async function liveStats(env: Env) {
  const n = shardCount(env);
  const per: number[] = [];
  for (let i = 0; i < n; i++) per.push(await hub(env, i).count().catch(() => 0));
  return { connected: per.reduce((a, b) => a + b, 0), shards: n, per_shard: per, max_per_shard: int(env.LIVE_MAX_SOCKETS_PER_HUB, DEFAULT_MAX_PER_HUB) };
}
