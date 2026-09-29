import type { User, Workspace } from "./api";

/**
 * Where a logged-in user belongs, per the routing rules:
 *   onboarding incomplete -> /onboarding
 *   not subscribed        -> /pricing   (admins are exempt: they operate the platform)
 *   subscribed            -> /dashboard
 */
export function homePath(user: User | null, workspace: Workspace | null): string {
  if (!user) return "/login";
  if (workspace && !workspace.onboardingCompleted) return "/onboarding";
  const isAdmin = user.role === "admin" || user.role === "super_admin";
  if (workspace && !workspace.subscribed && !isAdmin) return "/pricing";
  return "/dashboard";
}
