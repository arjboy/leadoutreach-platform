import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, type User, type Workspace } from "./api";

interface AuthState {
  user: User | null;
  workspaces: Workspace[];
  /** The user's primary workspace (first created). */
  workspace: Workspace | null;
  isAdmin: boolean;
  loading: boolean;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [loading, setLoading] = useState(true);

  const refresh = async () => {
    try {
      const me = await api.me();
      setUser(me.user);
      setWorkspaces(me.workspaces);
    } catch {
      setUser(null);
      setWorkspaces([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const logout = async () => {
    await api.logout();
    setUser(null);
    setWorkspaces([]);
  };

  return <AuthContext.Provider value={{
        user,
        workspaces,
        workspace: workspaces[0] ?? null,
        isAdmin: user?.role === "admin" || user?.role === "super_admin",
        loading,
        refresh,
        logout,
      }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
