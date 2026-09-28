import { useNavigate } from "react-router-dom";
import { useAuth } from "../AuthContext";

export default function Dashboard() {
  const { user, workspaces, logout } = useAuth();
  const navigate = useNavigate();

  const signOut = async () => {
    await logout();
    navigate("/login");
  };

  return (
    <div className="app-shell">
      <header className="app-header">
        <span className="brand">LeadOutreach</span>
        <div className="app-header-right">
          <span className="muted">{user?.email}</span>
          <button className="ghost" onClick={signOut}>
            Log out
          </button>
        </div>
      </header>
      <main className="app-main">
        <h1>Welcome{user?.name ? `, ${user.name}` : ""}.</h1>
        <p className="muted">
          Workspace: {workspaces[0]?.name ?? "—"}
          {!user?.emailVerified && " · Email not verified yet"}
        </p>
        <p className="muted">
          This is the foundation slice: signup, login, sessions, and a workspace. Leads, CRM, campaigns, the AI
          assistant, and everything else in the plan build on top of this, one phase at a time.
        </p>
      </main>
    </div>
  );
}
