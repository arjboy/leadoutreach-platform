import { getSessionUser } from "./session";
import type { SessionRow, SessionUser } from "./session";
import type { Env } from "./types";
import { json, timingSafeEqualStr } from "./util";

export interface AdminUser extends SessionUser {
  role: "admin" | "super_admin";
}

export interface AdminContext {
  user: AdminUser;
  session: SessionRow;
}

/**
 * Admin-only gate for everything under /api/admin/*. Reuses getSessionUser (a session is required first),
 * then requires role 'admin' or 'super_admin'. 401 when there's no session at all, 403 when logged in but
 * not an admin.
 *
 * Bootstrap escape hatch: there is no admin UI yet to promote the first admin, so while the `users` table
 * has zero rows with role != 'user', the FIRST admin-route request may instead present the
 * X-Bootstrap-Admin-Token header matching env.BOOTSTRAP_ADMIN_TOKEN; on a match the requesting (already
 * logged-in) user is promoted to 'super_admin' and the request proceeds. The zero-admins condition is
 * re-checked from the DB on every call (never cached), so this path is dead the instant any admin exists --
 * a second bootstrap attempt with the correct token after that is rejected with a normal 403.
 */
export async function requireAdmin(env: Env, req: Request): Promise<AdminContext | Response> {
  const result = await getSessionUser(env, req);
  if (!result) return json({ error: "Not authenticated" }, 401);

  const userRow = await env.DB.prepare(`SELECT role FROM users WHERE id = ?1`)
    .bind(result.user.id)
    .first<{ role: string }>();
  const role = userRow?.role ?? "user";

  if (role === "admin" || role === "super_admin") {
    return { user: { ...result.user, role }, session: result.session };
  }

  const adminCount = await env.DB.prepare(`SELECT COUNT(*) AS c FROM users WHERE role != 'user'`).first<{
    c: number;
  }>();
  const noAdminsYet = (adminCount?.c ?? 0) === 0;

  if (noAdminsYet && env.BOOTSTRAP_ADMIN_TOKEN) {
    const presented = req.headers.get("x-bootstrap-admin-token") || "";
    if (presented && (await timingSafeEqualStr(presented, env.BOOTSTRAP_ADMIN_TOKEN))) {
      const now = new Date().toISOString();
      await env.DB.prepare(`UPDATE users SET role = 'super_admin', updated_at = ?2 WHERE id = ?1`)
        .bind(result.user.id, now)
        .run();
      return { user: { ...result.user, role: "super_admin" }, session: result.session };
    }
  }

  return json({ error: "Admin access required" }, 403);
}
