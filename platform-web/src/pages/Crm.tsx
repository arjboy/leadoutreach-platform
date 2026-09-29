import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, PIPELINES, type Lead, type Pipeline } from "../api";
import { errText, Page, useWs } from "../PageBits";

export default function Crm() {
  const ws = useWs();
  const navigate = useNavigate();
  const [leads, setLeads] = useState<Lead[]>([]);
  const [total, setTotal] = useState(0);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    if (!ws) return;
    api.listLeads(ws, { limit: 200 }).then((r) => { setLeads(r.leads); setTotal(r.total); }).catch((e) => setErr(errText(e)));
  };
  useEffect(load, [ws]); // eslint-disable-line react-hooks/exhaustive-deps

  const move = async (l: Lead, to: Pipeline) => {
    setLeads((ls) => ls.map((x) => (x.id === l.id ? { ...x, pipeline: to } : x)));
    try { await api.updateLead(ws, l.id, { pipeline: to }); } catch (e) { setErr(errText(e)); load(); }
  };

  return (
    <Page title="CRM pipeline">
      {err && <p className="error">{err}</p>}
      {total > leads.length && <p className="muted small">Showing the first {leads.length} of {total} leads. Use the Leads page to filter the rest.</p>}
      <div className="kanban">
        {PIPELINES.map((p) => {
          const col = leads.filter((l) => l.pipeline === p);
          return (
            <div key={p} className="kanban-col">
              <div className="kanban-head">{p} <span className="faint">{col.length}</span></div>
              {col.map((l) => (
                <div key={l.id} className="kanban-card">
                  <div onClick={() => navigate(`/leads/${l.id}`)} style={{ cursor: "pointer" }}>
                    <strong>{l.name}</strong>
                    <div className="faint small">{l.company || l.city}</div>
                  </div>
                  <select value={l.pipeline} onChange={(e) => move(l, e.target.value as Pipeline)}>
                    {PIPELINES.map((x) => <option key={x}>{x}</option>)}
                  </select>
                </div>
              ))}
            </div>
          );
        })}
      </div>
    </Page>
  );
}
