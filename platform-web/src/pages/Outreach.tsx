import { useEffect, useState } from "react";
import { wsApi, type Rec } from "../api";
import { errText, Notice, Page, useWs } from "../PageBits";

interface Step { delay_days: number; subject: string; body: string }

export default function Outreach() {
  const ws = useWs();
  const [seqs, setSeqs] = useState<Rec[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [status, setStatus] = useState<Rec | null>(null);
  const [msgs, setMsgs] = useState<Rec[]>([]);
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);

  useEffect(() => {
    if (!ws) return;
    wsApi.get<{ items: Rec[] }>(ws, "sequences").then((r) => setSeqs(r.items)).catch((e) => setErr(errText(e)));
    wsApi.get(ws, "outreach/status").then(setStatus).catch(() => {});
    wsApi.get<{ items: Rec[] }>(ws, "outreach/messages?limit=20").then((r) => setMsgs(r.items)).catch(() => {});
  }, [ws, tick]);

  const create = async () => {
    try {
      const s = await wsApi.post(ws, "sequences", { name });
      setName("");
      setOpen(s.id);
      reload();
    } catch (e) {
      setErr(errText(e));
    }
  };
  const run = async () => {
    setErr(null);
    try {
      const r = await wsApi.post(ws, "outreach/run");
      setInfo(r.reason === "email_not_configured" ? "Nothing sent: no email provider is configured on this server yet." : `Processed ${r.processed}: ${r.sent} sent, ${r.failed} failed.`);
      reload();
    } catch (e) {
      setErr(errText(e));
    }
  };

  return (
    <Page title="Outreach" actions={<button onClick={run}>Send due messages now</button>}>
      {status && !status.email_configured && <Notice>Email sending isn't configured on this server yet, so sequences can be built and leads enrolled, but nothing will be sent.</Notice>}
      {info && <p className="muted small">{info}</p>}
      {err && <p className="error">{err}</p>}
      <div className="admin-inline-form">
        <input placeholder="New sequence name" value={name} onChange={(e) => setName(e.target.value)} />
        <button onClick={create} disabled={!name.trim()}>Create sequence</button>
      </div>
      {seqs.length === 0 && <div className="empty-state"><h3>No sequences yet</h3></div>}
      {seqs.map((s) => (
        <div key={s.id} className="seq-card">
          <div className="seq-head" onClick={() => setOpen(open === s.id ? null : s.id)}>
            <strong>{s.name}</strong>
            <span className="muted small">{s.status} · {s.step_count} steps · {s.active_enrollments} active</span>
          </div>
          {open === s.id && <SequenceEditor ws={ws} id={s.id} onChanged={reload} />}
        </div>
      ))}
      <h2 className="admin-h2">Recent messages</h2>
      {msgs.length === 0 ? (
        <p className="muted small">No messages sent yet.</p>
      ) : (
        <table className="data-table static">
          <thead><tr><th>When</th><th>Lead</th><th>Subject</th><th>Status</th></tr></thead>
          <tbody>
            {msgs.map((m) => (
              <tr key={m.id}>
                <td className="muted small">{new Date(m.ts).toLocaleString()}</td>
                <td>{m.lead_name}</td>
                <td>{m.subject}</td>
                <td>{m.status}{m.error ? ` — ${m.error}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Page>
  );
}

function SequenceEditor({ ws, id, onChanged }: { ws: string; id: string; onChanged: () => void }) {
  const [steps, setSteps] = useState<Step[]>([]);
  const [seq, setSeq] = useState<Rec | null>(null);
  const [enr, setEnr] = useState<Rec[]>([]);
  const [leads, setLeads] = useState<Rec[]>([]);
  const [pick, setPick] = useState<string[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    wsApi.get(ws, `sequences/${id}`).then((r) => { setLoaded(true); setSeq(r.sequence); setSteps(r.steps.map((s: Rec) => ({ delay_days: s.delay_days, subject: s.subject, body: s.body }))); });
    wsApi.get<{ items: Rec[] }>(ws, `sequences/${id}/enrollments`).then((r) => setEnr(r.items));
    wsApi.get<{ leads: Rec[] }>(ws, "leads?limit=100").then((r) => setLeads(r.leads.filter((l) => l.email)));
  }, [ws, id, tick]);

  const act = async (fn: () => Promise<unknown>, ok: string) => {
    setMsg(null);
    try { await fn(); setMsg(ok); setTick((t) => t + 1); onChanged(); } catch (e) { setMsg(errText(e)); }
  };
  if (!loaded) return <div className="seq-body"><p className="muted small">Loading…</p></div>;
  const upd = (i: number, k: keyof Step, v: string | number) => setSteps(steps.map((s, j) => (j === i ? { ...s, [k]: v } : s)));

  return (
    <div className="seq-body">
      <p className="muted small">Placeholders: {"{{name}} {{company}} {{city}} {{niche}}"}. A lead that replies or advances past "contacted" is automatically taken out of the sequence.</p>
      {steps.map((s, i) => (
        <div key={i} className="step-row">
          <label>Wait (days)<input type="number" min={0} value={s.delay_days} onChange={(e) => upd(i, "delay_days", Number(e.target.value))} /></label>
          <label>Subject<input value={s.subject} onChange={(e) => upd(i, "subject", e.target.value)} /></label>
          <label>Body<textarea rows={4} value={s.body} onChange={(e) => upd(i, "body", e.target.value)} /></label>
          <button className="ghost" onClick={() => setSteps(steps.filter((_, j) => j !== i))}>Remove step</button>
        </div>
      ))}
      <div className="admin-inline-form">
        <button className="ghost" onClick={() => setSteps([...steps, { delay_days: steps.length ? 3 : 0, subject: "", body: "" }])}>Add step</button>
        <button onClick={() => act(() => wsApi.put(ws, `sequences/${id}/steps`, { steps }), "Steps saved.")}>Save steps</button>
        <select value={seq?.status ?? "draft"} onChange={(e) => act(() => wsApi.put(ws, `sequences/${id}`, { status: e.target.value }), "Status updated.")}>
          <option value="draft">draft</option><option value="active">active</option><option value="paused">paused</option>
        </select>
        <button className="ghost" onClick={() => { if (confirm("Delete this sequence?")) act(() => wsApi.del(ws, `sequences/${id}`), "Deleted."); }}>Delete</button>
      </div>
      {msg && <p className="muted small">{msg}</p>}
      <h3 className="admin-h2">Enroll leads (only leads with an email)</h3>
      <div className="lead-pick">
        {leads.map((l) => (
          <label key={l.id}><input type="checkbox" checked={pick.includes(l.id)} onChange={(e) => setPick(e.target.checked ? [...pick, l.id] : pick.filter((x) => x !== l.id))} /> {l.name} <span className="faint">{l.email}</span></label>
        ))}
        {leads.length === 0 && <span className="muted small">No leads with an email yet.</span>}
      </div>
      <button disabled={!pick.length} onClick={async () => { try { const r = await wsApi.post(ws, `sequences/${id}/enroll`, { lead_ids: pick }); setPick([]); setTick((t) => t + 1); onChanged(); setMsg(`Enrolled ${r.enrolled}, skipped ${r.skipped.length}.`); } catch (e) { setMsg(errText(e)); } }}>Enroll selected</button>
      {enr.length > 0 && (
        <table className="data-table static">
          <thead><tr><th>Lead</th><th>Status</th><th>Next step</th><th>Due</th><th /></tr></thead>
          <tbody>
            {enr.map((e) => (
              <tr key={e.id}>
                <td>{e.lead_name}</td><td>{e.status}</td><td>{e.next_position + 1}</td>
                <td className="muted small">{e.next_run_at ? new Date(e.next_run_at).toLocaleString() : "—"}</td>
                <td>{e.status === "active" && <button className="ghost" onClick={() => act(() => wsApi.del(ws, `sequences/${id}/enrollments/${e.id}`), "Stopped.")}>Stop</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
