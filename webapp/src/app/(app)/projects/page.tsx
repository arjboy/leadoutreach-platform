"use client";
import { useEffect, useState } from "react";
import { useApp } from "@/components/session";
import { Empty, Modal, Pill, useToast } from "@/components/ui";
import { sb } from "@/lib/supabase";

export default function Projects() {
  const { projects, projectId, setProjectId, reload } = useApp();
  const toast = useToast();
  const [name, setName] = useState("");
  const [rename, setRename] = useState<{ id: number; name: string } | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  useEffect(() => { (async () => {
    const out: Record<string, number> = {};
    const d = await sb().from("lo_leads").select("id", { count: "exact", head: true }).is("project_id", null); out.default = d.count || 0;
    await Promise.all(projects.map(async (p) => { const r = await sb().from("lo_leads").select("id", { count: "exact", head: true }).eq("project_id", p.id); out[p.id] = r.count || 0; }));
    setCounts(out);
  })(); }, [projects]);

  async function add() {
    const { data, error } = await sb().from("lo_projects").insert({ name: name.trim() }).select("id").single();
    if (error) { toast(error.code === "23505" ? "A project with that name exists." : error.message, "err"); return; }
    setName(""); await reload(); if (data) setProjectId(data.id);
  }
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="page-head"><div className="grow"><h1>Projects</h1><div className="muted">Keep separate niches, clients or campaigns apart. Leads, searches and campaigns belong to one project.</div></div></div>
      <div className="row"><input className="input" style={{ maxWidth: 300 }} placeholder="New project name" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && name.trim() && add()} /><button className="btn primary" disabled={!name.trim()} onClick={add}>Create project</button></div>
      <div className="grid g2">
        <div className="card row"><div style={{ flex: 1 }}><b>Default project</b><div className="muted small">{counts.default ?? "…"} leads</div></div>{projectId == null ? <Pill role="accent">active</Pill> : <button className="btn sm" onClick={() => setProjectId(null)}>Open</button>}</div>
        {projects.map((p) => (
          <div key={p.id} className="card row"><div style={{ flex: 1 }}><b>{p.name}</b><div className="muted small">{counts[p.id] ?? "…"} leads</div></div>
            {projectId === p.id ? <Pill role="accent">active</Pill> : <button className="btn sm" onClick={() => setProjectId(p.id)}>Open</button>}
            <button className="btn sm ghost" onClick={() => setRename({ id: p.id, name: p.name })}>Rename</button>
            <button className="btn sm ghost" onClick={async () => { if (confirm(`Delete “${p.name}” and its ${counts[p.id] || 0} leads permanently?`)) { await sb().from("lo_projects").delete().eq("id", p.id); if (projectId === p.id) setProjectId(null); reload(); } }}>Delete</button></div>))}
      </div>
      {projects.length === 0 && <div className="card"><Empty title="No extra projects" hint="Everything lives in the Default project until you create one." /></div>}
      {rename && <Modal title="Rename project" onClose={() => setRename(null)} actions={<><button className="btn" onClick={() => setRename(null)}>Cancel</button><button className="btn primary" disabled={!rename.name.trim()} onClick={async () => { const { error } = await sb().from("lo_projects").update({ name: rename.name.trim() }).eq("id", rename.id); if (error) toast(error.message, "err"); else { setRename(null); reload(); } }}>Save</button></>}>
        <input className="input" autoFocus value={rename.name} onChange={(e) => setRename({ ...rename, name: e.target.value })} /></Modal>}
    </div>
  );
}
