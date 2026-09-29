import type { ReactNode } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { useAuth } from "./AuthContext";

interface NavItem {
  icon: string;
  label: string;
  path?: string; // omitted = not built yet
}
interface NavGroup {
  label?: string;
  items: NavItem[];
}

const NAV: NavGroup[] = [
  { items: [{ icon: "⌂", label: "Overview", path: "/dashboard" }, { icon: "✦", label: "AI Assistant" }] },
  {
    label: "Lead generation",
    items: [
      { icon: "⌕", label: "Leads", path: "/leads" },
      { icon: "◎", label: "CRM" },
      { icon: "↗", label: "Outreach" },
    ],
  },
  {
    label: "Marketing",
    items: [
      { icon: "◈", label: "Campaigns" },
      { icon: "◉", label: "Ads" },
      { icon: "◇", label: "Social" },
      { icon: "✎", label: "Content" },
    ],
  },
  {
    label: "Insights",
    items: [
      { icon: "◫", label: "Analytics" },
      { icon: "◎", label: "Attribution" },
    ],
  },
  {
    items: [
      { icon: "▣", label: "Desktop App" },
      { icon: "⚡", label: "Integrations" },
      { icon: "⚙", label: "Settings" },
    ],
  },
];

function initials(name: string, email: string): string {
  const source = name.trim() || email;
  const parts = source.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return source.slice(0, 2).toUpperCase();
}

export default function AppShell({ children }: { children: ReactNode }) {
  const { user, isAdmin } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="sidebar-brand brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </div>
        {NAV.map((group, gi) => (
          <div className="nav-group" key={gi}>
            {group.label && <div className="nav-group-label">{group.label}</div>}
            {group.items.map((item) => {
              const active = item.path && location.pathname === item.path;
              return (
                <div
                  key={item.label}
                  className={`nav-item${active ? " active" : ""}${!item.path ? " disabled" : ""}`}
                  onClick={() => item.path && navigate(item.path)}
                  title={item.path ? undefined : "Not built yet"}
                >
                  <span className="nav-icon">{item.icon}</span>
                  {item.label}
                </div>
              );
            })}
          </div>
        ))}
        {isAdmin && (
          <div className="nav-group">
            <div className="nav-item" onClick={() => navigate("/admin")}>
              <span className="nav-icon">⚙</span>Admin panel
            </div>
          </div>
        )}
        <div className="sidebar-footer">
          <span className="faint small">{user?.email}</span>
          <span className="avatar">{user ? initials(user.name, user.email) : ""}</span>
        </div>
      </aside>
      <div className="main">{children}</div>
    </div>
  );
}
