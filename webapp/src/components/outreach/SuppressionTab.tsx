"use client";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "../session";
import { Empty, Skeleton, fmtDate, useToast } from "../ui";
import { sb } from "@/lib/supabase";
import { normalizePhone } from "@/lib/phone";

interface S { id: number; phone_norm: string; email: string; reason: string; added_at: string }

export default function SuppressionTab() {
  const { profile } = useApp();
  const toast = useToast();
  const [rows, setRows] = useState<S[] | null>(null);
  const [v, setV] = useState(""); const [reason, setReason] = useState("");
  const load = useCallback(async () => { const { data } = await sb().from("lo_suppression").select("*").order("added_at", { ascending: false }).limit(500); setRows((data as S[]) || []); }, []);
  useEffect(() => { load(); }, [load]);
  async function add() {
    const t = v.trim(); if (!t) return;
    const isEmail = t.includes("@");
    const phone = isEmail ? "" : normalizePhone(t, profile.country_code);
    if (!isEmail && !phone) { toast("That doesn't look like a valid phone number or email.", "err"); return; }
    await sb().from("lo_suppression").insert({ phone_norm: phone, email: isEmail ? t.toLowerCase() : "", reason: reason || "manual" });
    if (phone) await sb().from("lo_leads").update({ status: "optout" }).eq("phone_norm", phone);
    if (isEmail) await sb().from("lo_leads").update({ status: "optout" }).ilike("email", t);
    setV(""); setReason(""); toast("Added — this contact will never be messaged.", "ok"); load();
  }
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="banner info small"><div>Checked before every send, across all projects and accounts. Replies like “stop” or “unsubscribe” are flagged on the lead; you decide whether to add them here.</div></div>
      <div className="row"><input className="input" style={{ maxWidth: 280 }} placeholder="Phone or email" value={v} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} /><input className="input" style={{ maxWidth: 240 }} placeholder="Reason (optional)" value={reason} onChange={(e) => setReason(e.target.value)} /><button className="btn primary" onClick={add} disabled={!v.trim()}>Add to list</button></div>
      {rows === null ? <Skeleton rows={3} /> : rows.length === 0 ? <div className="card"><Empty title="Nobody on the list" /></div> : (
        <div className="table-wrap"><table><thead><tr><th>Contact</th><th>Reason</th><th>Added</th><th /></tr></thead><tbody>{rows.map((r) => (
          <tr key={r.id}><td className="mono">{r.email || `+${r.phone_norm}`}</td><td className="muted">{r.reason}</td><td className="muted small">{fmtDate(r.added_at)}</td>
            <td style={{ textAlign: "right" }}><button className="btn sm ghost" onClick={async () => { if (confirm("Remove from the do-not-contact list? Only do this if they asked to be contacted again.")) { await sb().from("lo_suppression").delete().eq("id", r.id); load(); } }}>Remove</button></td></tr>))}</tbody></table></div>)}
    </div>
  );
}
