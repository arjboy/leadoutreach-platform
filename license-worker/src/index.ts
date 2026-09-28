import { handleAdmin } from "./admin";
import { handleIntegration } from "./integrations";
import { handleLive } from "./live";
import { handlePublic } from "./public";
import { cleanup } from "./ratelimit";
import { handleSite } from "./site";
import type { Env } from "./types";

const CSP =
  "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; " +
  "base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

const BASE_HEADERS: Record<string, string> = {
  "x-content-type-options": "nosniff",
  "x-frame-options": "DENY",
  "referrer-policy": "no-referrer",
  "strict-transport-security": "max-age=31536000; includeSubDomains",
  "cross-origin-resource-policy": "same-origin",
};

/** Security headers for every response (API, admin, 404, health). HTML/JS assets additionally get the CSP. */
function harden(res: Response, page = false): Response {
  const r = new Response(res.body, res);
  for (const [k, v] of Object.entries(BASE_HEADERS)) r.headers.set(k, v);
  if (page) r.headers.set("content-security-policy", CSP);
  else if (!r.headers.has("content-security-policy")) r.headers.set("content-security-policy", "default-src 'none'; frame-ancestors 'none'");
  if (page) r.headers.set("cache-control", "no-cache");
  else if (!r.headers.has("cache-control")) r.headers.set("cache-control", "no-store");
  return r;
}
const secure = (res: Response) => harden(res, true);

export { LiveHub } from "./live";

export default {
  async fetch(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const res = await route(req, env, ctx);
    // a 101 upgrade carries the websocket: rebuilding the Response would drop it
    return res.status === 101 ? res : harden(res);
  },
} satisfies ExportedHandler<Env>;

async function route(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
  {
    const url = new URL(req.url);
    const p = url.pathname;

    if (p === "/v1/live") return handleLive(req, env);
    if (p.startsWith("/v1/integrations/")) return handleIntegration(req, env, p);
    if (p.startsWith("/v1/")) {
      if (Math.random() < 0.01) ctx.waitUntil(cleanup(env).catch(() => {}));
      const res = await handlePublic(req, env, p);
      // No CORS headers on purpose: the desktop client is not a browser.
      return res;
    }
    if (p.startsWith("/admin/api/") || p === "/admin/api") return handleAdmin(req, env, url);

    if (p === "/admin" || p.startsWith("/admin/")) {
      if (req.method !== "GET" && req.method !== "HEAD") return new Response("Method Not Allowed", { status: 405 });
      if (p === "/admin") return Response.redirect(url.origin + "/admin/" + url.search, 308);
      let rel = p.slice("/admin".length) || "/";
      if (rel === "/") rel = "/index.html";
      const assetUrl = new URL(rel, url.origin);
      const res = await env.ASSETS.fetch(new Request(assetUrl, { method: req.method }));
      return secure(res);
    }
    if (p === "/favicon.ico" || p === "/favicon-32.png" || p === "/apple-touch-icon.png") {
      const res = await env.ASSETS.fetch(new Request(new URL(p, url.origin), { method: "GET" }));
      const r = new Response(res.body, res);
      r.headers.set("cache-control", "public, max-age=86400");
      return r;
    }
    if (p === "/site.css") {
      const res = await env.ASSETS.fetch(new Request(new URL("/site.css", url.origin), { method: "GET" }));
      return secure(res);
    }
    const site = await handleSite(req, env, p);
    if (site) return secure(site);
    if (p === "/healthz") {
      return new Response(JSON.stringify({ ok: true, service: "leadgen-license" }), {
        headers: { "content-type": "application/json", "cache-control": "no-store" },
      });
    }
    return new Response(JSON.stringify({ error: { code: "not_found", message: "Not found" } }), {
      status: 404,
      headers: { "content-type": "application/json", "cache-control": "no-store" },
    });
  }
}
