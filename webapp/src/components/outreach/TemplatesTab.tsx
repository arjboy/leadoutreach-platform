"use client";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "../session";
import { Empty, Modal, Pill, Skeleton, useToast } from "../ui";
import { sb } from "@/lib/supabase";
import { MERGE_TAGS, mergeTemplate } from "@/lib/merge";

interface Tpl { id: number; name: string; channel: "email" | "whatsapp"; subject: string; body: string }
const STARTERS: Omit<Tpl, "id">[] = [
  { name: "Intro — no website", channel: "whatsapp", subject: "", body: "Hi {first_name}, I noticed {name} in {city} doesn't have a website yet. I help local {niche} businesses get online — happy to share a quick idea if useful?\n\n{my_signature}" },
  { name: "Intro — email", channel: "email", subject: "Quick idea for {name}", body: "Hi {first_name},\n\nI came across {name} in {city} and had a quick idea to help you get more customers online. Would you be open to a short chat this week?\n\n{my_signature}" },
];

export default function TemplatesTab() {
  const { profile } = useApp();
  const toast = useToast();
  const [rows, setRows] = useState<Tpl[] | null>(null);
  const [edit, setEdit] = useState<Partial<Tpl> | null>(null);
  const load = useCallback(async () => { const { data } = await sb().from("lo_templates").select("*").order("name"); setRows((data as Tpl[]) || []); }, []);
  useEffect(() => { load(); }, [load]);

  async function save() {
    const t = edit!;
    const row = { name: (t.name || "").trim(), channel: t.channel || "whatsapp", subject: t.subject || "", body: t.body || "" };
    const { error } = t.id ? await sb().from("lo_templates").update(row).eq("id", t.id) : await sb().from("lo_templates").insert(row);
    if (error) toast(error.message, "err"); else { setEdit(null); load(); }
  }
  const sample = { name: "Sunrise Dental Clinic", city: "Pune", niche: "dentist" };
  const sender = { my_name: profile.display_name, my_signature: profile.signature };

  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="row"><div style={{ flex: 1 }} className="muted">Merge tags: {MERGE_TAGS.map((t) => `{${t}}`).join("  ")}</div><button className="btn primary" onClick={() => setEdit({ channel: "whatsapp", name: "", subject: "", body: "" })}>New template</button></div>
      {rows === null ? <Skeleton rows={3} /> : rows.length === 0 ? (
        <div className="card"><Empty title="No templates yet" hint="Start from a ready-made one and edit it." action={<button className="btn primary" onClick={async () => { await sb().from("lo_templates").insert(STARTERS); load(); }}>Add starter templates</button>} /></div>
      ) : <div className="grid g2">{rows.map((t) => (
        <div key={t.id} className="card col"><div className="row"><h3 style={{ flex: 1 }}>{t.name}</h3><Pill role={t.channel === "email" ? "info" : "success"}>{t.channel}</Pill></div>
          {t.subject && <div style={{ fontWeight: 600 }}>{t.subject}</div>}<div className="muted" style={{ whiteSpace: "pre-wrap", maxHeight: 120, overflow: "hidden" }}>{t.body}</div>
          <div className="row"><button className="btn sm" onClick={() => setEdit(t)}>Edit</button><button className="btn sm ghost" onClick={async () => { if (confirm(`Delete “${t.name}”?`)) { await sb().from("lo_templates").delete().eq("id", t.id); load(); } }}>Delete</button></div></div>))}</div>}
      {edit && (
        <Modal title={edit.id ? "Edit template" : "New template"} onClose={() => setEdit(null)} actions={<><button className="btn" onClick={() => setEdit(null)}>Cancel</button><button className="btn primary" disabled={!(edit.name || "").trim() || !(edit.body || "").trim()} onClick={save}>Save</button></>}>
          <div className="grid g2"><label className="field">Name<input className="input" value={edit.name || ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} autoFocus /></label>
            <label className="field">Channel<select value={edit.channel} onChange={(e) => setEdit({ ...edit, channel: e.target.value as Tpl["channel"] })}><option value="whatsapp">WhatsApp</option><option value="email">Email</option></select></label></div>
          {edit.channel === "email" && <label className="field">Subject<input className="input" value={edit.subject || ""} onChange={(e) => setEdit({ ...edit, subject: e.target.value })} /></label>}
          <label className="field">Message<textarea style={{ minHeight: 140 }} value={edit.body || ""} onChange={(e) => setEdit({ ...edit, body: e.target.value })} /></label>
          <div className="row" style={{ gap: 6 }}>{MERGE_TAGS.map((t) => <button key={t} type="button" className="btn sm" onClick={() => setEdit({ ...edit, body: `${edit.body || ""}{${t}}` })}>{`{${t}}`}</button>)}</div>
          <div className="card flat"><div className="caption">Preview</div>{edit.channel === "email" && <div style={{ fontWeight: 600, margin: "6px 0" }}>{mergeTemplate(edit.subject || "", sample, sender)}</div>}<div style={{ whiteSpace: "pre-wrap" }}>{mergeTemplate(edit.body || "", sample, sender)}</div></div>
        </Modal>)}
    </div>
  );
}
