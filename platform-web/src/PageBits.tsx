import type { ReactNode } from "react";
import AppShell from "./AppShell";
import { useAuth } from "./AuthContext";
import { ApiError } from "./api";

export function errText(e: unknown): string {
  return e instanceof ApiError ? e.message : "Something went wrong. Try again.";
}

export function useWs(): string {
  const { workspace } = useAuth();
  return workspace?.id ?? "";
}

/** App page frame: sidebar + title row. */
export function Page({ title, actions, children }: { title: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <AppShell>
      <div className="app-main">
        <div className="page-header">
          <h1>{title}</h1>
          <div className="actions">{actions}</div>
        </div>
        {children}
      </div>
    </AppShell>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  return <p className="pricing-notice notice-left">{children}</p>;
}
