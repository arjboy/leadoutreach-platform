import { useState, type ReactNode } from "react";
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
  { items: [{ icon: "⌂", label: "Overview", path: "/dashboard" }, { icon: "✦", label: "AI Assistant", path: "/assistant" }] },
  {
    label: "Lead generation",
    items: [
      { icon: "⌕", label: "Leads", path: "/leads" },
      { icon: "◎", label: "CRM", path: "/crm" },
      { icon: "↗", label: "Outreach", path: "/outreach" },
      { icon: "⇉", label: "Workflows", path: "/workflows" },
    ],
  },
  {
    label: "Marketing",
    items: [
      { icon: "◈", label: "Campaigns", path: "/campaigns" },
      { icon: "◉", label: "Ads", path: "/ads" },
      { icon: "◇", label: "Social", path: "/social" },
      { icon: "✎", label: "Content", path: "/content" },
      { icon: "▤", label: "Media", path: "/media" },
    ],
  },
  {
    label: "Insights",
    items: [
      { icon: "◫", label: "Analytics", path: "/analytics" },
      { icon: "◎", label: "Attribution", path: "/attribution" },
    ],
  },
  {
    items: [
      { icon: "▣", label: "Desktop App", path: "/desktop" },
      { icon: "⚡", label: "Integrations", path: "/integrations" },
      { icon: "⚙", label: "Settings", path: "/settings" },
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
  const { user, isAdmin, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const go = (path: string) => { setOpen(false); navigate(path); };

  return (
    <div className="shell">
      <div className="mobile-bar">
        <button className="menu-btn" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(true)}>☰</button>
        <span className="brand"><span className="brand-mark">✦</span> LeadOutreach</span>
      </div>
      {open && <div className="sidebar-overlay" onClick={() => setOpen(false)} />}
      <aside className={`sidebar${open ? " open" : ""}`}>
        <div className="sidebar-brand brand">
          <span className="brand-mark">✦</span> LeadOutreach
        </div>
        {NAV.map((group, gi) => (
          <div className="nav-group" key={gi}>
            {group.label && <div className="nav-group-label">{group.label}</div>}
            {group.items.map((item) => {
              const active = item.path && (location.pathname === item.path || location.pathname.startsWith(item.path + "/"));
              return (
                <div
                  key={item.label}
                  className={`nav-item${active ? " active" : ""}${!item.path ? " disabled" : ""}`}
                  onClick={() => item.path && go(item.path)}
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
            <div className="nav-item" onClick={() => go("/admin")}>
              <span className="nav-icon">⚙</span>Admin panel
            </div>
          </div>
        )}
        <div className="sidebar-footer">
          <span className="sidebar-user">
            <span className="faint small sidebar-email">{user?.email}</span>
            <a href="#logout" className="small faint" onClick={(e) => { e.preventDefault(); logout().then(() => navigate("/login")); }}>Log out</a>
          </span>
          <span className="avatar">{user ? initials(user.name, user.email) : ""}</span>
        </div>
      </aside>
      <div className="main">{children}</div>
    </div>
  );
}
