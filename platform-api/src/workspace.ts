import { getSessionUser } from "./session";
import type { SessionRow, SessionUser } from "./session";
import type { Env } from "./types";
import { json } from "./util";

export type WorkspaceRole = "owner" | "admin" | "member";

export interface WorkspaceContext {
  user: SessionUser;
  session: SessionRow;
  role: WorkspaceRole;
}

/**
 * Tenant-isolation gate for everything under /api/workspaces/:workspaceId/*. Requires a session first (401
 * if none), then requires the session user to be a row in workspace_members for this exact workspaceId (403
 * "Not a member of this workspace" otherwise). A workspaceId arriving from a URL param must NEVER be trusted
 * without this check -- without it, any logged-in user could read or write any other workspace's leads by
 * guessing/enumerating workspace ids.
 *
 * The matched role (owner/admin/member) is returned for callers that want it later, but this task does not
 * enforce any role-based restriction within the CRM routes -- owner/admin/member can all read/write leads.
 */
export async function requireWorkspaceMember(
  env: Env,
  req: Request,
  workspaceId: string,
): Promise<WorkspaceContext | Response> {
  const result = await getSessionUser(env, req);
  if (!result) return json({ error: "Not authenticated" }, 401);

  if (!workspaceId) return json({ error: "Not a member of this workspace" }, 403);

  const member = await env.DB.prepare(`SELECT role FROM workspace_members WHERE workspace_id = ?1 AND user_id = ?2`)
    .bind(workspaceId, result.user.id)
    .first<{ role: WorkspaceRole }>();
  if (!member) return json({ error: "Not a member of this workspace" }, 403);

  return { user: result.user, session: result.session, role: member.role };
}
