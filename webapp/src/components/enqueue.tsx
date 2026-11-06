"use client";
import { useEffect, useState } from "react";
import { Modal, useToast } from "./ui";
import { useApp } from "./session";
import { sb } from "@/lib/supabase";
import { mergeTemplate } from "@/lib/merge";
import type { Lead } from "@/lib/leads";

interface Tpl { id: number; name: string; channel: "email" | "whatsapp"; subject: string; body: string }
interface Acct { id: number; channel: string; label: string; is_default: boolean }

/** Adds leads to the outreach queue with merged messages (port of the desktop compose/enqueue flow). */
export function EnqueueModal({ leads, onClose, onDone, campaignId = null }: { leads: Lead[]; onClose: () => void; onDone: () => void; campaignId?: number | null }) {
  const { profile } = useApp();
  const toast = useToast();
  const [channel, setChannel] = useState<"email" | "whatsapp">("whatsapp");
  const [tpls, setTpls] = useState<Tpl[]>([]);
  const [accts, setAccts] = useState<Acct[]>([]);
  const [tplId, setTplId] = useState<number | "">("");
  const [acctId, setAcctId] = useState<number | "">("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { (async () => {
    const [t, a] = await Promise.all([sb().from("lo_templates").select("*").order("name"), sb().from("lo_accounts").select("id,channel,label,is_default")]);
    setTpls((t.data as Tpl[]) || []); setAccts((a.data as Acct[]) || []);
  })(); }, []);

  const tplsFor = tpls.filter((t) => t.channel === channel);
  const acctsFor = accts.filter((a) => a.channel === channel);
  useEffect(() => { setTplId(tplsFor[0]?.id ?? ""); setAcctId(acctsFor.find((a) => a.is_default)?.id ?? acctsFor[0]?.id ?? ""); }, [channel, tpls, accts]); // eslint-disable-line

  const tpl = tplsFor.find((t) => t.id === tplId);
  const target = (l: Lead) => (channel === "email" ? l.email.trim() : l.phone_norm);
  const ok = leads.filter((l) => target(l) && l.status !== "optout");
  const sender = { my_name: profile.display_name, my_signature: profile.signature };

  async function add() {
    if (!tpl) return;
    setBusy(true);
    const rows = ok.map((l) => ({ lead_id: l.id, campaign_id: campaignId, channel, account_id: acctId || null, template_id: tpl.id, subject: mergeTemplate(tpl.subject, l, sender), body: mergeTemplate(tpl.body, l, sender) }));
    let added = 0;
    for (let i = 0; i < rows.length; i += 200) {
      const { error, data } = await sb().from("lo_queue").insert(rows.slice(i, i + 200)).select("id");
      if (error) { toast(error.message, "err"); setBusy(false); return; }
      added += data?.length || 0;
    }
    await sb().from("lo_leads").update({ status: "queued" }).in("id", ok.map((l) => l.id)).eq("status", "new");
    toast(`${added} added to the ${channel} queue`, "ok"); setBusy(false); onDone(); onClose();
  }

  return (
    <Modal title={`Add ${leads.length} lead${leads.length === 1 ? "" : "s"} to outreach`} onClose={onClose}
      actions={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !tpl || ok.length === 0} onClick={add}>{busy ? "Adding…" : `Add ${ok.length} to queue`}</button></>}>
      <div className="row">{(["whatsapp", "email"] as const).map((c) => <button key={c} className={`btn ${channel === c ? "primary" : ""}`} onClick={() => setChannel(c)}>{c === "email" ? "Email" : "WhatsApp"}</button>)}</div>
      <label className="field">Template
        <select value={tplId} onChange={(e) => setTplId(Number(e.target.value))}>{tplsFor.length === 0 && <option value="">No {channel} templates — create one in Outreach → Templates</option>}{tplsFor.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}</select></label>
      <label className="field">Send from
        <select value={acctId} onChange={(e) => setAcctId(Number(e.target.value))}>{acctsFor.length === 0 && <option value="">Default (add an account in Outreach → Accounts)</option>}{acctsFor.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}</select></label>
      {leads.length - ok.length > 0 && <div className="banner warn small">{leads.length - ok.length} lead{leads.length - ok.length === 1 ? " has" : "s have"} no {channel === "email" ? "email address" : "valid phone number"} (or opted out) and will be left out.</div>}
      {tpl && ok[0] && <div className="card flat"><div className="caption">Preview · {ok[0].name}</div>{channel === "email" && <div style={{ fontWeight: 600, margin: "6px 0" }}>{mergeTemplate(tpl.subject, ok[0], sender)}</div>}<div style={{ whiteSpace: "pre-wrap" }}>{mergeTemplate(tpl.body, ok[0], sender)}</div></div>}
    </Modal>
  );
}
