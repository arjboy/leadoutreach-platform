"use client";
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useApp } from "@/components/session";
import { Empty, Modal, Pill, PIPELINE, PIPELINE_ROLE, SCORE_ROLE, Skeleton, useToast } from "@/components/ui";
import { EnqueueModal } from "@/components/enqueue";
import { sb } from "@/lib/supabase";
import { inProject, type Lead } from "@/lib/leads";

interface Camp { id: number; name: string; channel: "email" | "whatsapp"; status: string; template_id: number | null }

/** Pipeline kanban (drag a lead between stages) + campaigns that queue a whole stage at once. */
export default function Campaigns() {
  const { projectId } = useApp();
  const toast = useToast();
  const [leads, setLeads] = useState<Lead[] | null>(null);
  const [camps, setCamps] = useState<Camp[]>([]);
  const [over, setOver] = useState<string | null>(null);
  const [newC, setNewC] = useState<{ name: string; channel: "email" | "whatsapp" } | null>(null);
  const [run, setRun] = useState<{ camp: Camp; stage: string } | null>(null);
  const [stage, setStage] = useState("New");

  const load = useCallback(async () => {
    const [l, c] = await Promise.all([
      inProject(sb().from("lo_leads").select("*"), projectId).order("updated_at", { ascending: false }).limit(1000),
      inProject(sb().from("lo_campaigns").select("*"), projectId).order("created_at", { ascending: false }),
    ]);
    setLeads((l.data as Lead[]) || []); setCamps((c.data as Camp[]) || []);
  }, [projectId]);
  useEffect(() => { load(); }, [load]);

  async function move(id: number, p: string) {
    setLeads((ls) => (ls || []).map((x) => (x.id === id ? { ...x, pipeline: p as Lead["pipeline"] } : x)));
    const { error } = await sb().from("lo_leads").update({ pipeline: p, updated_at: new Date().toISOString() }).eq("id", id);
    if (error) { toast(error.message, "err"); load(); } else await sb().from("lo_activity").insert({ lead_id: id, kind: "edit", detail: `Stage → ${p}` });
  }
  async function create() {
    const { error } = await sb().from("lo_campaigns").insert({ project_id: projectId, name: newC!.name.trim(), channel: newC!.channel });
    if (error) toast(error.message, "err"); else { setNewC(null); load(); }
  }

  return (
    <div className="col" style={{ gap: 20 }}>
      <div className="page-head"><div className="grow"><h1>Campaigns</h1><div className="muted">Drag leads between stages. {leads ? `${leads.length} leads` : ""}</div></div></div>
      {leads === null ? <Skeleton rows={5} /> : leads.length === 0 ? <div className="card"><Empty title="No leads in this project" action={<Link className="btn primary" href="/search">Find leads</Link>} /></div> : (
        <div className="kanban">{PIPELINE.map((p) => {
          const col = leads.filter((l) => l.pipeline === p);
          return (
            <div key={p} className={`lane ${over === p ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(p); }} onDragLeave={() => setOver(null)}
              onDrop={(e) => { e.preventDefault(); setOver(null); const id = Number(e.dataTransfer.getData("text/plain")); if (id) move(id, p); }}>
              <div className="row" style={{ justifyContent: "space-between" }}><Pill role={PIPELINE_ROLE[p]}>{p}</Pill><span className="muted small">{col.length}</span></div>
              {col.slice(0, 60).map((l) => (
                <div key={l.id} className="kcard" draggable onDragStart={(e) => e.dataTransfer.setData("text/plain", String(l.id))}>
                  <Link href={`/leads/${l.id}`} style={{ fontWeight: 600 }}>{l.name || "(unnamed)"}</Link>
                  <div className="row small muted" style={{ gap: 6, marginTop: 4 }}><Pill role={SCORE_ROLE[l.score]}>{l.score}</Pill>{l.city}</div>
                  <select className="small" style={{ height: 26, marginTop: 8 }} value={l.pipeline} aria-label="Move to stage" onChange={(e) => move(l.id, e.target.value)}>{PIPELINE.map((x) => <option key={x}>{x}</option>)}</select></div>))}
              {col.length > 60 && <div className="faint small">+{col.length - 60} more — see Leads</div>}
            </div>);
        })}</div>)}

      <section className="col"><div className="row"><h2 style={{ flex: 1 }}>Campaigns</h2><button className="btn primary" onClick={() => setNewC({ name: "", channel: "whatsapp" })}>New campaign</button></div>
        {camps.length === 0 ? <div className="card"><Empty title="No campaigns yet" hint="A campaign adds every lead in a stage to the outreach queue with your chosen template." /></div> : (
          <div className="grid g2">{camps.map((c) => (
            <div key={c.id} className="card col"><div className="row"><h3 style={{ flex: 1 }}>{c.name}</h3><Pill role={c.channel === "email" ? "info" : "success"}>{c.channel}</Pill></div>
              <div className="row"><select style={{ width: 150, height: 30 }} value={stage} onChange={(e) => setStage(e.target.value)}>{PIPELINE.map((x) => <option key={x}>{x}</option>)}</select>
                <button className="btn sm primary" onClick={() => setRun({ camp: c, stage })}>Queue this stage</button>
                <button className="btn sm ghost" onClick={async () => { if (confirm(`Delete campaign “${c.name}”?`)) { await sb().from("lo_campaigns").delete().eq("id", c.id); load(); } }}>Delete</button></div></div>))}</div>)}
      </section>

      {newC && <Modal title="New campaign" onClose={() => setNewC(null)} actions={<><button className="btn" onClick={() => setNewC(null)}>Cancel</button><button className="btn primary" disabled={!newC.name.trim()} onClick={create}>Create</button></>}>
        <label className="field">Name<input className="input" autoFocus value={newC.name} onChange={(e) => setNewC({ ...newC, name: e.target.value })} /></label>
        <div className="row">{(["whatsapp", "email"] as const).map((c) => <button key={c} className={`btn ${newC.channel === c ? "primary" : ""}`} onClick={() => setNewC({ ...newC, channel: c })}>{c === "email" ? "Email" : "WhatsApp"}</button>)}</div></Modal>}
      {run && leads && <EnqueueModal campaignId={run.camp.id} leads={leads.filter((l) => l.pipeline === run.stage)} onClose={() => setRun(null)} onDone={load} />}
    </div>
  );
}
