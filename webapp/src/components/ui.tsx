"use client";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

export const SCORE_ROLE: Record<string, string> = { High: "accent", Medium: "info", Low: "neutral" };
export const PIPELINE_ROLE: Record<string, string> = { New: "neutral", Contacted: "info", Replied: "violet", Won: "success", Lost: "danger" };
export const STATUS_ROLE: Record<string, string> = { new: "neutral", queued: "info", sent: "violet", replied: "success", optout: "danger", bad: "warning" };
export const QUEUE_ROLE: Record<string, string> = { pending: "neutral", sending: "info", sent: "success", failed: "danger", skipped: "warning", needs_review: "warning" };
export const PIPELINE = ["New", "Contacted", "Replied", "Won", "Lost"] as const;

export const Pill = ({ role = "neutral", children }: { role?: string; children: ReactNode }) => <span className={`pill ${role}`}>{children}</span>;
export const Dot = () => <i className="dot" />;

export function Modal({ title, children, onClose, actions }: { title: string; children: ReactNode; onClose: () => void; actions?: ReactNode }) {
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()} role="dialog" aria-modal="true" aria-label={title}>
      <div className="modal">
        <h2>{title}</h2>
        {children}
        {actions && <div className="row" style={{ justifyContent: "flex-end" }}>{actions}</div>}
      </div>
    </div>
  );
}

export const Empty = ({ title, hint, action }: { title: string; hint?: string; action?: ReactNode }) => (
  <div className="empty"><h3 style={{ color: "var(--text)" }}>{title}</h3>{hint && <div style={{ maxWidth: 420 }}>{hint}</div>}{action}</div>
);

export const Skeleton = ({ rows = 5 }: { rows?: number }) => (
  <div className="col" aria-busy="true">{Array.from({ length: rows }).map((_, i) => <div key={i} className="skel" style={{ height: 36 }} />)}</div>
);

export const Bar = ({ value, max }: { value: number; max: number }) => <div className="bar"><i style={{ width: `${max ? Math.min(100, (value / max) * 100) : 0}%` }} /></div>;

interface Toast { id: number; msg: string; kind: "ok" | "err" | "" }
const ToastCtx = createContext<(msg: string, kind?: Toast["kind"]) => void>(() => {});
export const useToast = () => useContext(ToastCtx);
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((msg: string, kind: Toast["kind"] = "") => {
    const id = Date.now() + Math.random();
    setItems((s) => [...s, { id, msg, kind }]);
    setTimeout(() => setItems((s) => s.filter((t) => t.id !== id)), kind === "err" ? 7000 : 3500);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">{items.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.msg}</div>)}</div>
    </ToastCtx.Provider>
  );
}

const P = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;
export const Icon = ({ name }: { name: string }) => {
  const d: Record<string, ReactNode> = {
    dashboard: <><rect x="3" y="3" width="7" height="9" rx="1.5" /><rect x="14" y="3" width="7" height="5" rx="1.5" /><rect x="14" y="12" width="7" height="9" rx="1.5" /><rect x="3" y="16" width="7" height="5" rx="1.5" /></>,
    search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></>,
    leads: <><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" /><circle cx="9" cy="7" r="4" /><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8" /></>,
    outreach: <><path d="m22 2-7 20-4-9-9-4z" /><path d="M22 2 11 13" /></>,
    campaigns: <><rect x="3" y="3" width="5" height="18" rx="1.5" /><rect x="10" y="3" width="5" height="12" rx="1.5" /><rect x="17" y="3" width="4" height="8" rx="1.5" /></>,
    projects: <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
    settings: <><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></>,
    menu: <path d="M3 6h18M3 12h18M3 18h18" />,
  };
  return <svg viewBox="0 0 24 24" {...P} aria-hidden>{d[name]}</svg>;
};

export const fmtDate = (s?: string | null) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");
