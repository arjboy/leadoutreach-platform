"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useApp } from "@/components/session";
import { Bar, Empty, Pill, PIPELINE, PIPELINE_ROLE, Skeleton, fmtDate } from "@/components/ui";
import { sb } from "@/lib/supabase";
import { inProject } from "@/lib/leads";

interface Stats { total: number; pipeline: Record<string, number>; score: Record<string, number>; queued: number; sentToday: number; searches: { id: number; niche: string; city: string; found: number; new_count: number; started_at: string; status: string }[] }

export default function Dashboard() {
  const { projectId, profile } = useApp();
  const [s, setS] = useState<Stats | null>(null);

  useEffect(() => {
    let live = true;
    (async () => {
      const base = () => inProject(sb().from("lo_leads").select("id", { count: "exact", head: true }), projectId);
      const day = new Date(); day.setHours(0, 0, 0, 0);
      const [total, ...rest] = await Promise.all([
        base(),
        ...PIPELINE.map((p) => base().eq("pipeline", p)),
        ...(["High", "Medium", "Low"] as const).map((x) => base().eq("score", x)),
        sb().from("lo_queue").select("id", { count: "exact", head: true }).eq("status", "pending"),
        sb().from("lo_history").select("id", { count: "exact", head: true }).eq("outcome", "sent").gte("ts", day.toISOString()),
      ]);
      const sr = await inProject(sb().from("lo_searches").select("id,niche,city,found,new_count,started_at,status"), projectId).order("started_at", { ascending: false }).limit(5);
      if (!live) return;
      const n = (i: number) => rest[i].count || 0;
      setS({ total: total.count || 0, pipeline: Object.fromEntries(PIPELINE.map((p, i) => [p, n(i)])), score: { High: n(5), Medium: n(6), Low: n(7) }, queued: n(8), sentToday: n(9), searches: (sr.data as Stats["searches"]) || [] });
    })();
    return () => { live = false; };
  }, [projectId]);

  if (!s) return <Skeleton rows={6} />;
  const hello = profile.display_name ? `Welcome back, ${profile.display_name.split(" ")[0]}` : "Dashboard";
  return (
    <div className="col" style={{ gap: 20 }}>
      <div className="page-head"><div className="grow"><h1>{hello}</h1><div className="muted">Your pipeline at a glance.</div></div>
        <Link className="btn primary" href="/search">Find leads</Link></div>
      <div className="grid g4">
        <div className="card stat"><span className="caption">Total leads</span><b>{s.total}</b></div>
        <div className="card stat"><span className="caption">High priority</span><b style={{ color: "var(--accent-text)" }}>{s.score.High}</b></div>
        <div className="card stat"><span className="caption">In outreach queue</span><b>{s.queued}</b></div>
        <div className="card stat"><span className="caption">Sent today</span><b>{s.sentToday}</b></div>
      </div>
      {s.total === 0 ? (
        <div className="card"><Empty title="No leads yet" hint="Search Google Places for local businesses, or import a CSV on the Leads page." action={<div className="row"><Link className="btn primary" href="/search">Find leads</Link><Link className="btn" href="/leads">Import CSV</Link></div>} /></div>
      ) : (
        <div className="grid g2">
          <div className="card col"><h3>Pipeline</h3>{PIPELINE.map((p) => (
            <div key={p} className="col" style={{ gap: 4 }}><div className="row" style={{ justifyContent: "space-between" }}><Pill role={PIPELINE_ROLE[p]}>{p}</Pill><b>{s.pipeline[p]}</b></div><Bar value={s.pipeline[p]} max={s.total} /></div>))}</div>
          <div className="card col"><h3>Lead score</h3>{(["High", "Medium", "Low"] as const).map((x) => (
            <div key={x} className="col" style={{ gap: 4 }}><div className="row" style={{ justifyContent: "space-between" }}><span>{x}</span><b>{s.score[x]}</b></div><Bar value={s.score[x]} max={s.total} /></div>))}
            <p className="faint small" style={{ margin: 0 }}>High = no website and a low or missing rating. Tune the threshold in Settings.</p></div>
        </div>
      )}
      <div className="card col"><h3>Recent searches</h3>
        {s.searches.length === 0 ? <div className="muted">No searches yet.</div> : <div className="table-wrap" style={{ border: 0 }}><table><thead><tr><th>Query</th><th>Found</th><th>New</th><th>When</th><th>Status</th></tr></thead><tbody>
          {s.searches.map((r) => <tr key={r.id}><td>{r.niche} in {r.city}</td><td>{r.found}</td><td>{r.new_count}</td><td className="muted">{fmtDate(r.started_at)}</td><td><Pill role={r.status === "done" ? "success" : r.status === "failed" ? "danger" : "info"}>{r.status}</Pill></td></tr>)}</tbody></table></div>}
      </div>
    </div>
  );
}
