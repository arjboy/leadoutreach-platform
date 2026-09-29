import { useEffect, useState } from "react";
import { wsApi, type Rec } from "../api";
import { errText, Page, useWs } from "../PageBits";

function useAnalytics() {
  const ws = useWs();
  const [d, setD] = useState<Rec | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (ws) wsApi.get(ws, "analytics?days=30").then(setD).catch((e) => setErr(errText(e)));
  }, [ws]);
  return { d, err };
}

function Bars({ rows, label, value }: { rows: Rec[]; label: string; value: string }) {
  const max = Math.max(1, ...rows.map((r) => Number(r[value])));
  if (!rows.length) return <p className="muted small">No data yet.</p>;
  return (
    <div className="bars">
      {rows.map((r) => (
        <div key={String(r[label])} className="bar-row">
          <span className="bar-label">{String(r[label])}</span>
          <span className="bar" style={{ width: `${(Number(r[value]) / max) * 100}%` }} />
          <span className="num small">{r[value]}</span>
        </div>
      ))}
    </div>
  );
}

export function AnalyticsPage() {
  const { d, err } = useAnalytics();
  return (
    <Page title="Analytics">
      {err && <p className="error">{err}</p>}
      {d && (
        <>
          <div className="stat-row">
            <div className="stat-cell"><div className="stat-value num">{d.totals.leads}</div><div className="stat-label">Leads</div></div>
            <div className="stat-cell"><div className="stat-value num">{d.totals.won ?? 0}</div><div className="stat-label">Won</div></div>
            <div className="stat-cell"><div className="stat-value num">{d.totals.won_value ?? 0}</div><div className="stat-label">Won deal value</div></div>
          </div>
          <h2 className="admin-h2">Pipeline</h2>
          <Bars rows={d.pipeline} label="pipeline" value="count" />
          <h2 className="admin-h2">New leads per day (last {d.days} days)</h2>
          <Bars rows={d.leads_per_day} label="day" value="count" />
          <h2 className="admin-h2">Tasks</h2>
          <p className="muted small">{d.tasks.total ?? 0} total · {d.tasks.done ?? 0} done · {d.tasks.overdue ?? 0} overdue</p>
          <h2 className="admin-h2">Outreach messages (last {d.days} days)</h2>
          <Bars rows={d.outreach_by_status} label="status" value="count" />
        </>
      )}
    </Page>
  );
}

export function AttributionPage() {
  const { d, err } = useAnalytics();
  return (
    <Page title="Attribution">
      {err && <p className="error">{err}</p>}
      {d && (
        <>
          <p className="muted small">What actually produced results, from your own lead and outreach data.</p>
          <h2 className="admin-h2">By outreach sequence</h2>
          {d.attribution_by_sequence.length === 0 ? <p className="muted small">No enrolled leads yet.</p> : (
            <table className="data-table static">
              <thead><tr><th>Sequence</th><th>Enrolled</th><th>Engaged</th><th>Won</th></tr></thead>
              <tbody>{d.attribution_by_sequence.map((r: Rec) => <tr key={r.sequence_id}><td>{r.name}</td><td>{r.enrolled}</td><td>{r.engaged}</td><td>{r.won}</td></tr>)}</tbody>
            </table>
          )}
          <h2 className="admin-h2">By lead source</h2>
          <Bars rows={d.sources} label="source" value="count" />
          <h2 className="admin-h2">Top niches</h2>
          <Bars rows={d.top_niches} label="niche" value="count" />
          <h2 className="admin-h2">Top cities</h2>
          <Bars rows={d.top_cities} label="city" value="count" />
        </>
      )}
    </Page>
  );
}
