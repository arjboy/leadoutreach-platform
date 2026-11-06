"use client";
import { useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { SessionProvider, useApp } from "@/components/session";
import { Icon, ToastProvider } from "@/components/ui";

const NAV: [string, string, string][] = [
  ["/dashboard", "Dashboard", "dashboard"], ["/search", "Search", "search"], ["/leads", "Leads", "leads"],
  ["/outreach", "Outreach", "outreach"], ["/campaigns", "Campaigns", "campaigns"], ["/projects", "Projects", "projects"], ["/settings", "Settings", "settings"],
];

function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const { profile, session, projects, projectId, setProjectId, signOut } = useApp();
  const [open, setOpen] = useState(false);
  if (path === "/onboarding") return <>{children}</>;
  return (
    <div className="shell">
      <aside className={`sidebar ${open ? "open" : ""}`} aria-label="Primary">
        <div className="brand"><i>L</i> LeadOutreach</div>
        <nav className="nav col" style={{ gap: 2 }}>
          {NAV.map(([href, label, icon]) => (
            <Link key={href} href={href} className={path === href || path.startsWith(href + "/") ? "active" : ""} onClick={() => setOpen(false)}><Icon name={icon} />{label}</Link>
          ))}
        </nav>
        <div className="side-foot">
          <div className="small"><b>{profile.display_name || "You"}</b><div className="faint" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{session.user.email}</div></div>
          <button className="btn sm" onClick={signOut}>Sign out</button>
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="btn ghost sm only-sm" aria-label="Menu" onClick={() => setOpen(!open)}><Icon name="menu" /></button>
          <div className="grow" />
          <label className="row small muted" style={{ gap: 8 }}>Project
            <select style={{ height: 30, width: 180 }} value={projectId ?? ""} onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : null)}>
              <option value="">Default project</option>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}

export default function AppLayout({ children }: { children: ReactNode }) {
  return <ToastProvider><SessionProvider><Shell>{children}</Shell></SessionProvider></ToastProvider>;
}
