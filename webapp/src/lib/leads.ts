"use client";
import type { SupabaseClient } from "@supabase/supabase-js";

export interface Lead {
  id: number; project_id: number | null; name: string; phone: string; phone_norm: string; email: string; website: string; instagram: string;
  address: string; city: string; niche: string; rating: number | null; reviews: number | null; score: "High" | "Medium" | "Low";
  pipeline: "New" | "Contacted" | "Replied" | "Won" | "Lost"; status: string; tags: string; notes: string; source: string; consent: string;
  created_at: string; updated_at: string; last_contacted: string | null;
}

/** Scope a query to the active project (null = the default project). */
export function inProject<T>(q: T, projectId: number | null): T {
  const b = q as unknown as { eq: (c: string, v: unknown) => T; is: (c: string, v: null) => T };
  return projectId == null ? b.is("project_id", null) : b.eq("project_id", projectId);
}

export async function logActivity(sb: SupabaseClient, leadId: number, kind: string, detail: string) {
  await sb.from("lo_activity").insert({ lead_id: leadId, kind, detail });
}

// --- CSV (import/export) --------------------------------------------------------------------------------------
export function parseCsv(text: string): string[][] {
  const rows: string[][] = []; let row: string[] = [], cell = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (q) { if (ch === '"') { if (text[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n" || ch === "\r") { if (ch === "\r" && text[i + 1] === "\n") i++; row.push(cell); cell = ""; if (row.some((c) => c.trim())) rows.push(row); row = []; }
    else cell += ch;
  }
  row.push(cell); if (row.some((c) => c.trim())) rows.push(row);
  return rows;
}
export const toCsv = (rows: (string | number | null | undefined)[][]) =>
  rows.map((r) => r.map((v) => { const s = v == null ? "" : String(v); return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; }).join(",")).join("\n");

export function download(name: string, mime: string, content: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type: mime }));
  a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export const EXPORT_COLS = ["name", "phone", "email", "website", "instagram", "address", "city", "niche", "rating", "reviews", "score", "pipeline", "status", "tags", "notes", "source", "consent", "created_at", "last_contacted"] as const;

const ALIASES: Record<string, string> = { "business name": "name", business: "name", company: "name", title: "name", mobile: "phone", "phone number": "phone", contact: "phone", telephone: "phone",
  "e-mail": "email", "email address": "email", url: "website", site: "website", reviews_count: "reviews", "review count": "reviews", category: "niche" };
export const headerKey = (h: string) => { const k = h.trim().toLowerCase(); return ALIASES[k] || k; };
