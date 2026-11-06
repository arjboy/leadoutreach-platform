"use client";
import { useEffect, useState } from "react";
import { Empty, Pill, Skeleton, fmtDate } from "../ui";
import { sb } from "@/lib/supabase";
import { download, toCsv } from "@/lib/leads";

interface H { id: number; channel: string; target: string; ts: string; outcome: string; lo_leads: { name: string } | null; lo_accounts: { label: string } | null }

/** Exportable send log (desktop: services/sendlog.py). */
export default function HistoryTab() {
  const [rows, setRows] = useState<H[] | null>(null);
  useEffect(() => { (async () => { const { data } = await sb().from("lo_history").select("id,channel,target,ts,outcome,lo_leads(name),lo_accounts(label)").order("ts", { ascending: false }).limit(500); setRows((data as unknown as H[]) || []); })(); }, []);
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="row"><div className="muted" style={{ flex: 1 }}>Every message sent. Used to avoid contacting the same person twice within your history window.</div>
        <button className="btn" disabled={!rows?.length} onClick={() => download("send-log.csv", "text/csv", toCsv([["when", "channel", "account", "lead", "target", "outcome"], ...(rows || []).map((r) => [r.ts, r.channel, r.lo_accounts?.label, r.lo_leads?.name, r.target, r.outcome])]))}>Export send log</button></div>
      {rows === null ? <Skeleton rows={4} /> : rows.length === 0 ? <div className="card"><Empty title="Nothing sent yet" /></div> : (
        <div className="table-wrap"><table><thead><tr><th>When</th><th>Lead</th><th>Channel</th><th>Account</th><th>Target</th><th>Outcome</th></tr></thead><tbody>{rows.map((r) => (
          <tr key={r.id}><td className="muted small">{fmtDate(r.ts)}</td><td>{r.lo_leads?.name || "—"}</td><td>{r.channel}</td><td className="muted">{r.lo_accounts?.label || "—"}</td><td className="mono">{r.target}</td><td><Pill role={r.outcome === "sent" ? "success" : "danger"}>{r.outcome}</Pill></td></tr>))}</tbody></table></div>)}
    </div>
  );
}
