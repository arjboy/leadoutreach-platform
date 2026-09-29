import { Hono } from "hono";
import { featureAllowed } from "./entitlements";
import type { Env } from "./types";
import { json } from "./util";
import { requireWorkspaceMember } from "./workspace";
import type { WorkspaceContext } from "./workspace";

export type WsVars = { ws: WorkspaceContext };
export type WsApp = Hono<{ Bindings: Env; Variables: WsVars }>;
export type WsCtx = import("hono").Context<{ Bindings: Env; Variables: WsVars }>;

/** A router whose every route requires membership of :workspaceId (tenant isolation), optionally behind a
 * soft feature gate (see featureAllowed). */
export function wsRouter(featureKey?: string): WsApp {
  const r = new Hono<{ Bindings: Env; Variables: WsVars }>();
  r.use("*", async (c, next) => {
    const workspaceId = c.req.param("workspaceId") ?? "";
    const res = await requireWorkspaceMember(c.env, c.req.raw, workspaceId);
    if (res instanceof Response) return res;
    c.set("ws", res);
    if (featureKey && !(await featureAllowed(c.env, workspaceId, featureKey))) {
      return json({ error: "This feature isn't included in your plan", feature: featureKey }, 403);
    }
    await next();
  });
  return r;
}

export const wsIdOf = (c: WsCtx) => c.req.param("workspaceId") ?? "";

export async function readBody(c: WsCtx): Promise<Record<string, unknown> | null> {
  try {
    const b = await c.req.json();
    return b && typeof b === "object" && !Array.isArray(b) ? (b as Record<string, unknown>) : {};
  } catch {
    return null;
  }
}

export function canManage(c: WsCtx): boolean {
  const role = c.get("ws").role;
  return role === "owner" || role === "admin";
}

export function paging(c: WsCtx): { limit: number; offset: number } {
  const l = Number(c.req.query("limit"));
  const o = Number(c.req.query("offset"));
  return {
    limit: Number.isFinite(l) && l > 0 ? Math.min(Math.floor(l), 200) : 50,
    offset: Number.isFinite(o) && o >= 0 ? Math.floor(o) : 0,
  };
}
