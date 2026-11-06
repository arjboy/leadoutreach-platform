"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useApp } from "@/components/session";
import { Empty, Modal, Pill, PIPELINE, PIPELINE_ROLE, SCORE_ROLE, STATUS_ROLE, Skeleton, useToast } from "@/components/ui";
import { EnqueueModal } from "@/components/enqueue";
import { sb } from "@/lib/supabase";
import { EXPORT_COLS, download, headerKey, inProject, parseCsv, toCsv, type Lead } from "@/lib/leads";
import { displayPhone, normalizePhone } from "@/lib/phone";
import { scoreLead } from "@/lib/scoring";

const PAGE = 50;
const SORTS: Record<string, [string, boolean]> = { newest: ["created_at", false], name: ["name", true], rating: ["rating", false], score: ["score", true] };

export default function Leads() {
  const { projectId, settings, profile } = useApp();
  const toast = useToast();
  const [rows, setRows] = useState<Lead[] | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [q, setQ] = useState(""); const [dq, setDq] = useState("");
  const [score, setScore] = useState(""); const [pipeline, setPipeline] = useState(""); const [status, setStatus] = useState(""); const [sort, setSort] = useState("newest");
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [enqueue, setEnqueue] = useState(false);
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState<string[][] | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => { const t = setTimeout(() => { setDq(q.trim()); setPage(0); }, 300); return () => clearTimeout(t); }, [q]);   // debounced search
  useEffect(() => { setPage(0); setSel(new Set()); }, [projectId, score, pipeline, status, sort]);

  const build = useCallback((head = false) => {
    let b = inProject(sb().from("lo_leads").select("*", head ? { count: "exact", head: true } : { count: "exact" }), projectId);
    if (score) b = b.eq("score", score); if (pipeline) b = b.eq("pipeline", pipeline); if (status) b = b.eq("status", status);
    if (dq) { const t = dq.replace(/[,()%]/g, " "); b = b.or(`name.ilike.%${t}%,phone.ilike.%${t}%,email.ilike.%${t}%,city.ilike.%${t}%,niche.ilike.%${t}%`); }
    return b;
  }, [projectId, score, pipeline, status, dq]);

  const load = useCallback(async () => {
    const [c, o] = SORTS[sort];
    const { data, count, error } = await build().order(c, { ascending: o, nullsFirst: false }).order("id", { ascending: false }).range(page * PAGE, page * PAGE + PAGE - 1);
    if (error) { toast(error.message, "err"); return; }
    setRows((data as Lead[]) || []); setTotal(count || 0);
  }, [build, page, sort, toast]);
  useEffect(() => { load(); }, [load]);

  const toggle = (id: number) => setSel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const selected = (rows || []).filter((r) => sel.has(r.id));

  async function bulkPipeline(p: string) {
    const { error } = await sb().from("lo_leads").update({ pipeline: p, updated_at: new Date().toISOString() }).in("id", [...sel]);
    if (error) toast(error.message, "err"); else { toast(`Moved ${sel.size} to ${p}`, "ok"); setSel(new Set()); load(); }
  }
  async function bulkSuppress() {
    if (!confirm(`Add ${selected.length} lead(s) to the do-not-contact list? They will never be messaged.`)) return;
    await sb().from("lo_suppression").insert(selected.map((l) => ({ phone_norm: l.phone_norm, email: l.email.trim().toLowerCase(), reason: "manual" })));
    await sb().from("lo_leads").update({ status: "optout" }).in("id", selected.map((l) => l.id));
    toast("Added to suppression list", "ok"); setSel(new Set()); load();
  }
  async function bulkDelete() {
    if (!confirm(`Delete ${sel.size} lead(s) permanently, including their activity and queued messages?`)) return;
    const { error } = await sb().from("lo_leads").delete().in("id", [...sel]);
    if (error) toast(error.message, "err"); else { toast("Deleted", "ok"); setSel(new Set()); load(); }
  }
  async function exportCsv() {
    const out: Lead[] = [];
    for (let from = 0; from < 20000; from += 1000) {
      const { data } = await build().order("id").range(from, from + 999);
      out.push(...((data as Lead[]) || [])); if (!data || data.length < 1000) break;
    }
    download(`leads-${new Date().toISOString().slice(0, 10)}.csv`, "text/csv", toCsv([[...EXPORT_COLS], ...out.map((l) => EXPORT_COLS.map((c) => (l as unknown as Record<string, string | number | null>)[c]))]));
    toast(`Exported ${out.length} leads`, "ok");
  }

  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="page-head"><div className="grow"><h1>Leads</h1><div className="muted">{total.toLocaleString()} {total === 1 ? "lead" : "leads"}</div></div>
        <button className="btn" onClick={() => fileRef.current?.click()}>Import CSV</button>
        <input ref={fileRef} type="file" accept=".csv,text/csv" hidden onChange={async (e) => { const f = e.target.files?.[0]; if (f) setImporting(parseCsv(await f.text())); e.target.value = ""; }} />
        <button className="btn" onClick={exportCsv}>Export CSV</button>
        <button className="btn primary" onClick={() => setAdding(true)}>Add lead</button></div>
      <div className="row">
        <input className="input" style={{ maxWidth: 320 }} placeholder="Search name, phone, email, city…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search leads" />
        <select style={{ width: 140 }} value={score} onChange={(e) => setScore(e.target.value)} aria-label="Score"><option value="">Any score</option>{["High", "Medium", "Low"].map((x) => <option key={x}>{x}</option>)}</select>
        <select style={{ width: 150 }} value={pipeline} onChange={(e) => setPipeline(e.target.value)} aria-label="Pipeline"><option value="">Any stage</option>{PIPELINE.map((x) => <option key={x}>{x}</option>)}</select>
        <select style={{ width: 140 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option>{["new", "queued", "sent", "replied", "optout", "bad"].map((x) => <option key={x}>{x}</option>)}</select>
        <select style={{ width: 140 }} value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort"><option value="newest">Newest</option><option value="name">Name</option><option value="rating">Rating</option><option value="score">Score</option></select>
      </div>
      {sel.size > 0 && (
        <div className="banner info row" role="region" aria-label="Bulk actions"><b>{sel.size} selected</b><div className="grow" style={{ flex: 1 }} />
          <select style={{ width: 150, height: 30 }} value="" onChange={(e) => e.target.value && bulkPipeline(e.target.value)}><option value="">Move to…</option>{PIPELINE.map((x) => <option key={x}>{x}</option>)}</select>
          <button className="btn sm primary" onClick={() => setEnqueue(true)}>Add to outreach</button>
          <button className="btn sm" onClick={bulkSuppress}>Do not contact</button><button className="btn sm danger" onClick={bulkDelete}>Delete</button></div>)}
      {rows === null ? <Skeleton rows={8} /> : rows.length === 0 ? (
        <div className="card"><Empty title={dq || score || pipeline || status ? "No leads match these filters" : "No leads yet"} hint={dq || score || pipeline || status ? "Try clearing a filter." : "Find leads with Search, import a CSV, or add one by hand."} /></div>
      ) : (
        <div className="table-wrap"><table>
          <thead><tr><th style={{ width: 36 }}><input type="checkbox" aria-label="Select page" checked={rows.every((r) => sel.has(r.id))} onChange={(e) => setSel(e.target.checked ? new Set(rows.map((r) => r.id)) : new Set())} /></th><th>Name</th><th>Phone</th><th className="hide-sm">Email</th><th className="hide-sm">City</th><th>Rating</th><th>Score</th><th>Stage</th><th>Status</th></tr></thead>
          <tbody>{rows.map((l) => (
            <tr key={l.id} className={sel.has(l.id) ? "sel" : ""}>
              <td><input type="checkbox" aria-label={`Select ${l.name}`} checked={sel.has(l.id)} onChange={() => toggle(l.id)} /></td>
              <td><Link href={`/leads/${l.id}`} style={{ fontWeight: 600 }}>{l.name || "(unnamed)"}</Link>{l.niche && <div className="faint small">{l.niche}</div>}</td>
              <td className="mono">{displayPhone(l.phone_norm, profile.country_code) || l.phone || "—"}</td>
              <td className="hide-sm muted">{l.email || "—"}</td><td className="hide-sm muted">{l.city || "—"}</td>
              <td>{l.rating == null ? <span className="faint">—</span> : `${Number(l.rating).toFixed(1)}${l.reviews != null ? ` (${l.reviews})` : ""}`}</td>
              <td><Pill role={SCORE_ROLE[l.score]}>{l.score}</Pill></td><td><Pill role={PIPELINE_ROLE[l.pipeline]}>{l.pipeline}</Pill></td><td><Pill role={STATUS_ROLE[l.status]}>{l.status}</Pill></td>
            </tr>))}</tbody></table></div>)}
      {total > PAGE && <div className="row" style={{ justifyContent: "space-between" }}><span className="muted small">Page {page + 1} of {Math.ceil(total / PAGE)}</span>
        <div className="row"><button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button><button className="btn sm" disabled={(page + 1) * PAGE >= total} onClick={() => setPage(page + 1)}>Next</button></div></div>}

      {enqueue && <EnqueueModal leads={selected} onClose={() => setEnqueue(false)} onDone={() => { setSel(new Set()); load(); }} />}
      {adding && <AddLead onClose={() => setAdding(false)} onDone={load} />}
      {importing && <ImportModal data={importing} onClose={() => setImporting(null)} onDone={load} />}
    </div>
  );
}

function AddLead({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const { projectId, settings, profile } = useApp();
  const toast = useToast();
  const [f, setF] = useState({ name: "", phone: "", email: "", website: "", city: "", niche: "", rating: "", consent: "" });
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  async function save() {
    const rating = f.rating === "" ? null : Number(f.rating);
    const { error } = await sb().from("lo_leads").insert({ project_id: projectId, name: f.name.trim(), phone: f.phone, phone_norm: normalizePhone(f.phone, profile.country_code), email: f.email.trim(), website: f.website.trim(), city: f.city.trim(), niche: f.niche.trim(), rating,
      score: scoreLead(rating, f.website, null, Number(settings.score_threshold) || 4, Number(settings.score_min_reviews) || 0), source: "manual", consent: f.consent });
    if (error) { toast(error.code === "23505" ? "A lead with this phone number already exists." : error.message, "err"); return; }
    toast("Lead added", "ok"); onDone(); onClose();
  }
  return (
    <Modal title="Add lead" onClose={onClose} actions={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={!f.name.trim()} onClick={save}>Save lead</button></>}>
      <div className="grid g2">
        <label className="field">Business name<input className="input" value={f.name} onChange={set("name")} autoFocus /></label>
        <label className="field">Phone<input className="input" value={f.phone} onChange={set("phone")} /></label>
        <label className="field">Email<input className="input" type="email" value={f.email} onChange={set("email")} /></label>
        <label className="field">Website<input className="input" value={f.website} onChange={set("website")} /></label>
        <label className="field">City<input className="input" value={f.city} onChange={set("city")} /></label>
        <label className="field">Niche<input className="input" value={f.niche} onChange={set("niche")} /></label>
        <label className="field">Rating (optional)<input className="input" inputMode="decimal" value={f.rating} onChange={set("rating")} /></label>
        <label className="field">Consent / source note<input className="input" value={f.consent} onChange={set("consent")} placeholder="e.g. enquired via website" /></label>
      </div>
    </Modal>
  );
}

function ImportModal({ data, onClose, onDone }: { data: string[][]; onClose: () => void; onDone: () => void }) {
  const { projectId, settings, profile } = useApp();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const keys = data[0].map(headerKey);
  const has = (k: string) => keys.includes(k);
  const body = data.slice(1);
  async function run() {
    setBusy(true);
    const thr = Number(settings.score_threshold) || 4, minR = Number(settings.score_min_reviews) || 0;
    let added = 0, dup = 0, bad = 0;
    for (const r of body) {
      const o: Record<string, string> = {}; keys.forEach((k, i) => (o[k] = (r[i] || "").trim()));
      if (!o.name && !o.phone) { bad++; continue; }
      const rating = o.rating ? Number(o.rating) : null, reviews = o.reviews ? parseInt(o.reviews, 10) : null;
      const { error } = await sb().from("lo_leads").insert({ project_id: projectId, name: o.name || "", phone: o.phone || "", phone_norm: normalizePhone(o.phone, profile.country_code), email: o.email || "", website: o.website || "", instagram: o.instagram || "", address: o.address || "", city: o.city || "", niche: o.niche || "", tags: o.tags || "", notes: o.notes || "", consent: o.consent || "",
        rating: Number.isFinite(rating as number) ? rating : null, reviews: Number.isFinite(reviews as number) ? reviews : null, score: scoreLead(rating, o.website, reviews, thr, minR), source: "import" });
      if (!error) added++; else if (error.code === "23505") dup++; else bad++;
    }
    setBusy(false); toast(`Imported ${added} · ${dup} duplicates skipped${bad ? ` · ${bad} unusable rows` : ""}`, "ok"); onDone(); onClose();
  }
  return (
    <Modal title="Import CSV" onClose={onClose} actions={<><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" disabled={busy || !body.length || !(has("name") || has("phone"))} onClick={run}>{busy ? "Importing…" : `Import ${body.length} rows`}</button></>}>
      <div className="muted">Recognised columns: {keys.filter((k) => EXPORT_COLS.includes(k as never)).join(", ") || "none"}. Duplicates (same phone or place) are skipped; phone numbers are normalised with +{profile.country_code}.</div>
      {!(has("name") || has("phone")) && <div className="banner danger">The file needs a <b>name</b> or <b>phone</b> column in its first row.</div>}
    </Modal>
  );
}
