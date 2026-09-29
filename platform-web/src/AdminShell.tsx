import { useEffect, useState, type ReactNode } from "react";
import { NavLink, useNavigate } from "react-router-dom";
import { ApiError } from "./api";

const ITEMS = [
  { to: "/admin/overview", label: "Overview" },
  { to: "/admin/users", label: "Users" },
  { to: "/admin/plans", label: "Plans" },
  { to: "/admin/features", label: "Features" },
  { to: "/admin/usage-metrics", label: "Usage metrics" },
  { to: "/admin/workspaces", label: "Workspaces" },
  { to: "/admin/audit", label: "Audit log" },
];

export default function AdminShell({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  return (
    <div className="shell">
      <div className="mobile-bar">
        <button className="menu-btn" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen(true)}>☰</button>
        <span className="brand"><span className="brand-mark">✦</span> Admin</span>
      </div>
      {open && <div className="sidebar-overlay" onClick={() => setOpen(false)} />}
      <aside className={`sidebar${open ? " open" : ""}`} onClick={() => setOpen(false)}>
        <div className="sidebar-brand brand">
          <span className="brand-mark">✦</span> Admin
        </div>
        <div className="nav-group">
          {ITEMS.map((i) => (
            <NavLink key={i.to} to={i.to} className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
              {i.label}
            </NavLink>
          ))}
        </div>
        <div className="nav-group">
          <div className="nav-item" onClick={() => navigate("/dashboard")}>
            ← Back to app
          </div>
        </div>
      </aside>
      <div className="main">
        <div className="app-main" key={title}>
          <div className="page-header">
            <h1>{title}</h1>
            <div className="actions">{actions}</div>
          </div>
          {children}
        </div>
      </div>
    </div>
  );
}

export function errMsg(err: unknown): string {
  return err instanceof ApiError ? err.message : "Something went wrong. Try again.";
}

/** Loads data on mount and whenever `reload()` is called. */
export function useLoad<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    fn()
      .then((d) => live && (setData(d), setError(null)))
      .catch((e) => live && setError(errMsg(e)));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...deps]);
  return { data, error, reload: () => setTick((t) => t + 1) };
}
