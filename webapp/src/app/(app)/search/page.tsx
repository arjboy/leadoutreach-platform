"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useApp } from "@/components/session";
import { Pill, fmtDate, useToast } from "@/components/ui";
import { api, sb } from "@/lib/supabase";
import { inProject } from "@/lib/leads";

interface Run { id: number; niche: string; city: string; found: number; new_count: number; started_at: string; status: string }
const lines = (s: string) => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);

/** niche list × city list => "<niche> in <city>", exactly like the desktop search page. */
export default function Search() {
  const { projectId, settings, reload } = useApp();
  const toast = useToast();
  const [niches, setNiches] = useState("");
  const [cities, setCities] = useState("");
  const [pages, setPages] = useState(2);
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<{ done: number; total: number; added: number; found: number; current: string } | null>(null);
  const [cancel, setCancel] = useState(false);
  const stopRef = useRef(false);
  const [runs, setRuns] = useState<Run[]>([]);
  const hasKey = !!settings.places_key_set;

  const loadRuns = async () => { const { data } = await inProject(sb().from("lo_searches").select("id,niche,city,found,new_count,started_at,status"), projectId).order("started_at", { ascending: false }).limit(15); setRuns((data as Run[]) || []); };
  useEffect(() => { loadRuns(); }, [projectId]); // eslint-disable-line

  const combos = lines(niches).flatMap((n) => lines(cities).map((c) => [n, c] as const));

  async function start() {
    setRunning(true); setCancel(false); stopRef.current = false;
    let added = 0, found = 0, i = 0;
    for (const [n, c] of combos) {
      if (stopRef.current) break;
      setProgress({ done: i, total: combos.length, added, found, current: `${n} in ${c}` });
      try { const r = await api<{ found: number; added: number }>("/api/search", { niche: n, city: c, projectId, pages }); added += r.added; found += r.found; }
      catch (e) { const err = e as Error & { code?: string }; toast(err.message, "err"); if (err.code === "no_key" || err.code === "other_device" || err.code === "unauthenticated") break; }
      i++;
    }
    setProgress({ done: i, total: combos.length, added, found, current: "" });
    setRunning(false); toast(`Search finished: ${added} new leads from ${found} results`, "ok"); loadRuns(); reload();
  }

  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="page-head"><div className="grow"><h1>Search</h1><div className="muted">Find local businesses by niche and city.</div></div></div>
      {!hasKey && <div className="banner warn"><div><b>Add your Google Places API key to search.</b> It's stored encrypted and used only for your searches. Get one in Google Cloud (enable “Places API (New)”). <Link href="/settings" style={{ textDecoration: "underline" }}>Open Settings</Link></div></div>}
      <div className="card col">
        <div className="grid g2">
          <label className="field">Niches (one per line or comma-separated)<textarea value={niches} onChange={(e) => setNiches(e.target.value)} placeholder={"dentist\ngym\nsalon"} /></label>
          <label className="field">Cities<textarea value={cities} onChange={(e) => setCities(e.target.value)} placeholder={"Pune\nNagpur"} /></label>
        </div>
        <div className="row"><label className="field" style={{ width: 200 }}>Depth<select value={pages} onChange={(e) => setPages(Number(e.target.value))}><option value={1}>Quick (up to 20 per query)</option><option value={2}>Standard (up to 40)</option><option value={3}>Deep (up to 60)</option></select></label>
          <div className="muted" style={{ flex: 1 }}>{combos.length ? `${combos.length} ${combos.length === 1 ? "search" : "searches"}: ${combos.slice(0, 3).map(([n, c]) => `${n} in ${c}`).join(", ")}${combos.length > 3 ? "…" : ""}` : "Enter at least one niche and one city."}</div>
          {running ? <button className="btn danger" onClick={() => { stopRef.current = true; setCancel(true); }}>{cancel ? "Stopping…" : "Stop"}</button>
            : <button className="btn primary" disabled={!combos.length || !hasKey} onClick={start}>Start search</button>}</div>
        {progress && <div className="col" style={{ gap: 6 }}><div className="bar"><i style={{ width: `${(progress.done / Math.max(1, progress.total)) * 100}%` }} /></div>
          <div className="muted small">{running ? `Searching ${progress.current}… ` : "Done. "}{progress.done}/{progress.total} · {progress.found} results · {progress.added} new leads</div></div>}
      </div>
      <div className="card col"><h3>History</h3>
        {runs.length === 0 ? <div className="muted">Nothing searched yet.</div> : <div className="table-wrap" style={{ border: 0 }}><table><thead><tr><th>Query</th><th>Found</th><th>New</th><th>Started</th><th>Status</th></tr></thead><tbody>
          {runs.map((r) => <tr key={r.id}><td>{r.niche} in {r.city}</td><td>{r.found}</td><td>{r.new_count}</td><td className="muted">{fmtDate(r.started_at)}</td><td><Pill role={r.status === "done" ? "success" : r.status === "failed" ? "danger" : "info"}>{r.status}</Pill></td></tr>)}</tbody></table></div>}
      </div>
    </div>
  );
}
