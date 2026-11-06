"use client";
import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useApp } from "@/components/session";
import { Pill, PIPELINE, PIPELINE_ROLE, SCORE_ROLE, STATUS_ROLE, Skeleton, fmtDate, useToast } from "@/components/ui";
import { EnqueueModal } from "@/components/enqueue";
import { sb, api } from "@/lib/supabase";
import { download, logActivity, type Lead } from "@/lib/leads";
import { displayPhone, normalizePhone, waLink } from "@/lib/phone";
import { scoreLead } from "@/lib/scoring";
import { looksLikeOptOut } from "@/lib/merge";

interface Act { id: number; ts: string; kind: string; detail: string }

export default function LeadDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { profile, settings } = useApp();
  const router = useRouter();
  const toast = useToast();
  const [lead, setLead] = useState<Lead | null>(null);
  const [acts, setActs] = useState<Act[]>([]);
  const [reply, setReply] = useState("");
  const [enqueue, setEnqueue] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [l, a] = await Promise.all([sb().from("lo_leads").select("*").eq("id", id).maybeSingle(), sb().from("lo_activity").select("id,ts,kind,detail").eq("lead_id", id).order("ts", { ascending: false }).limit(100)]);
    if (!l.data) { toast("Lead not found", "err"); router.replace("/leads"); return; }
    setLead(l.data as Lead); setActs((a.data as Act[]) || []);
  }, [id, router, toast]);
  useEffect(() => { load(); }, [load]);

  async function patch(p: Partial<Lead>, note?: string) {
    const { error } = await sb().from("lo_leads").update({ ...p, updated_at: new Date().toISOString() }).eq("id", id);
    if (error) { toast(error.code === "23505" ? "Another lead already uses that phone number." : error.message, "err"); return false; }
    if (note) await logActivity(sb(), Number(id), "edit", note);
    await load(); return true;
  }
  if (!lead) return <Skeleton rows={6} />;
  const field = (k: keyof Lead, label: string, type = "text") => (
    <label className="field">{label}<input className="input" type={type} defaultValue={String(lead[k] ?? "")} key={`${k}-${lead.updated_at}`}
      onBlur={async (e) => {
        const v = e.target.value.trim(); if (v === String(lead[k] ?? "")) return;
        const extra: Partial<Lead> = {};
        if (k === "phone") extra.phone_norm = normalizePhone(v, profile.country_code);
        if (k === "website") extra.score = scoreLead(lead.rating, v, lead.reviews, Number(settings.score_threshold) || 4, Number(settings.score_min_reviews) || 0);
        await patch({ [k]: v, ...extra } as Partial<Lead>, `${label} updated`);
      }} /></label>);

  async function logReply() {
    const t = reply.trim(); if (!t) return;
    await logActivity(sb(), lead!.id, "reply", t);
    await patch({ pipeline: "Replied", status: "replied" });
    if (looksLikeOptOut(t)) toast("This reply looks like an opt-out. Consider marking Do not contact.", "err");
    setReply("");
  }
  async function suppress() {
    if (!confirm("Add this lead to the do-not-contact list? They will never be messaged.")) return;
    await sb().from("lo_suppression").insert({ phone_norm: lead!.phone_norm, email: lead!.email.trim().toLowerCase(), reason: "manual" });
    await patch({ status: "optout" }, "Marked do not contact"); toast("Added to the do-not-contact list", "ok");
  }
  async function exportOne() {
    const { data: hist } = await sb().from("lo_history").select("channel,target,ts,outcome").eq("lead_id", lead!.id);
    download(`lead-${lead!.id}.json`, "application/json", JSON.stringify({ lead, activity: acts, contact_history: hist }, null, 2));
  }
  async function del() {
    if (!confirm("Permanently delete this lead and all its data? This cannot be undone.")) return;
    const { error } = await sb().from("lo_leads").delete().eq("id", lead!.id);
    if (error) toast(error.message, "err"); else { toast("Lead deleted", "ok"); router.replace("/leads"); }
  }
  async function enrich() {
    setBusy(true);
    try { const r = await api<{ emails: string[] }>("/api/enrich", { leadId: lead!.id }); toast(r.emails.length ? `Found ${r.emails.join(", ")}` : "No email found on that site", r.emails.length ? "ok" : ""); await load(); }
    catch (e) { toast(e instanceof Error ? e.message : "Failed", "err"); } finally { setBusy(false); }
  }

  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="page-head"><div className="grow"><Link className="muted small" href="/leads">← Leads</Link><h1>{lead.name || "(unnamed)"}</h1>
        <div className="row" style={{ gap: 8, marginTop: 6 }}><Pill role={SCORE_ROLE[lead.score]}>{lead.score}</Pill><Pill role={PIPELINE_ROLE[lead.pipeline]}>{lead.pipeline}</Pill><Pill role={STATUS_ROLE[lead.status]}>{lead.status}</Pill></div></div>
        {lead.phone_norm && <a className="btn" href={waLink(lead.phone_norm)} target="_blank" rel="noreferrer">Open WhatsApp</a>}
        {lead.email && <a className="btn" href={`mailto:${lead.email}`}>Email</a>}
        <button className="btn primary" onClick={() => setEnqueue(true)}>Add to outreach</button></div>
      <div className="grid g2">
        <div className="card col"><h3>Details</h3>
          <div className="grid g2">{field("name", "Business name")}{field("phone", "Phone")}{field("email", "Email", "email")}{field("website", "Website")}{field("instagram", "Instagram")}{field("city", "City")}{field("niche", "Niche")}{field("address", "Address")}{field("tags", "Tags")}{field("consent", "Consent / source note")}</div>
          <div className="muted small">{displayPhone(lead.phone_norm, profile.country_code) && `Normalised: ${displayPhone(lead.phone_norm, profile.country_code)} · `}Rating {lead.rating == null ? "unknown" : `${Number(lead.rating).toFixed(1)} (${lead.reviews ?? 0} reviews)`} · Source {lead.source || "—"} · Added {fmtDate(lead.created_at)}</div>
          <div className="row">
            <label className="field" style={{ minWidth: 160 }}>Pipeline stage<select value={lead.pipeline} onChange={(e) => patch({ pipeline: e.target.value as Lead["pipeline"] }, `Stage → ${e.target.value}`)}>{PIPELINE.map((p) => <option key={p}>{p}</option>)}</select></label>
            {lead.website && <button className="btn" disabled={busy} onClick={enrich} style={{ alignSelf: "flex-end" }}>{busy ? "Looking…" : "Find email on website"}</button>}</div>
          <label className="field">Notes<textarea defaultValue={lead.notes} key={`n-${lead.updated_at}`} onBlur={(e) => e.target.value !== lead.notes && patch({ notes: e.target.value }, "Notes updated")} /></label>
        </div>
        <div className="card col"><h3>Activity</h3>
          <div className="row"><input className="input" style={{ flex: 1 }} placeholder="Log a reply from this lead…" value={reply} onChange={(e) => setReply(e.target.value)} onKeyDown={(e) => e.key === "Enter" && logReply()} /><button className="btn" disabled={!reply.trim()} onClick={logReply}>Log reply</button></div>
          {acts.length === 0 ? <div className="muted">No activity yet.</div> : <div className="col" style={{ gap: 8, maxHeight: 420, overflow: "auto" }}>{acts.map((a) => (
            <div key={a.id} className="row" style={{ alignItems: "flex-start", gap: 10 }}><Pill role={a.kind === "reply" ? "success" : a.kind === "send_failed" ? "danger" : "neutral"}>{a.kind}</Pill><div style={{ flex: 1 }}>{a.detail}<div className="faint small">{fmtDate(a.ts)}</div></div></div>))}</div>}
        </div>
      </div>
      <div className="card"><h3>Privacy</h3><p className="muted" style={{ margin: "6px 0 12px" }}>Export everything held about this lead, stop all contact, or erase it completely.</p>
        <div className="row"><button className="btn" onClick={exportOne}>Export this lead (JSON)</button><button className="btn" onClick={suppress}>Do not contact</button><button className="btn danger" onClick={del}>Delete lead</button></div></div>
      {enqueue && <EnqueueModal leads={[lead]} onClose={() => setEnqueue(false)} onDone={load} />}
    </div>
  );
}
