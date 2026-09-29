import type { ReactNode } from "react";
import { Navigate } from "react-router-dom";
import { useAuth } from "./AuthContext";

/** Logged in only. */
export default function RequireAuth({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="loading-screen">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

/** The app proper: logged in, onboarding finished, and (unless admin) a trial/active subscription. */
export function RequireApp({ children }: { children: ReactNode }) {
  const { user, workspace, isAdmin, loading } = useAuth();
  if (loading) return <div className="loading-screen">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  if (workspace && !workspace.onboardingCompleted) return <Navigate to="/onboarding" replace />;
  if (workspace && !workspace.subscribed && !isAdmin) return <Navigate to="/pricing" replace />;
  return <>{children}</>;
}

/** Admin panel. The server enforces this independently on every /api/admin/* call. */
export function RequireAdmin({ children }: { children: ReactNode }) {
  const { user, isAdmin, loading } = useAuth();
  if (loading) return <div className="loading-screen">Loading…</div>;
  if (!user) return <Navigate to="/login" replace />;
  if (!isAdmin) return <Navigate to="/dashboard" replace />;
  return <>{children}</>;
}
