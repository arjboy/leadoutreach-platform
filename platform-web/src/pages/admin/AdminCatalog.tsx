import { useState, type FormEvent } from "react";
import { adminApi } from "../../api";
import AdminShell, { errMsg, useLoad } from "../../AdminShell";

const KEY_RE = /^[a-z][a-z0-9_]{1,63}$/;

export function AdminFeatures() {
  const { data, error, reload } = useLoad(() => adminApi.features());
  const [key, setKey] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [err, setErr] = useState<string | null>(null);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await adminApi.createFeature({ key, title, description });
      setKey(""); setTitle(""); setDescription("");
      reload();
    } catch (x) {
      setErr(errMsg(x));
    }
  };
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); reload(); } catch (x) { setErr(errMsg(x)); }
  };

  return (
    <AdminShell title="Features">
      <p className="muted small admin-intro">Features are the things plans can grant (e.g. <code>crm</code>, <code>ai_assistant</code>). Defining one here is what makes it available to gate on — nothing is built in.</p>
      <form className="admin-inline-form" onSubmit={add}>
        <input placeholder="key (snake_case)" value={key} onChange={(e) => setKey(e.target.value.toLowerCase())} />
        <input placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
        <input placeholder="Description (optional)" value={description} onChange={(e) => setDescription(e.target.value)} />
        <button type="submit" disabled={!KEY_RE.test(key) || !title.trim()}>Add feature</button>
      </form>
      {(error || err) && <p className="error">{error || err}</p>}
      {data && data.features.length === 0 && <div className="empty-state"><h3>No features yet</h3></div>}
      {data && data.features.length > 0 && (
        <table className="data-table static">
          <thead><tr><th>Key</th><th>Title</th><th>Description</th><th>Active</th><th /></tr></thead>
          <tbody>
            {data.features.map((f) => (
              <tr key={f.key}>
                <td><code>{f.key}</code></td>
                <td>{f.title}</td>
                <td className="muted">{f.description}</td>
                <td>
                  <input type="checkbox" checked={!!f.active} onChange={(e) => act(() => adminApi.updateFeature(f.key, { active: e.target.checked }))} />
                </td>
                <td>
                  <button className="ghost" onClick={() => { if (confirm(`Delete feature "${f.key}"? It's removed from every plan and override.`)) act(() => adminApi.deleteFeature(f.key)); }}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </AdminShell>
  );
}

export function AdminMetrics() {
  const { data, error, reload } = useLoad(() => adminApi.metrics());
  const [key, setKey] = useState("");
  const [title, setTitle] = useState("");
  const [unit, setUnit] = useState("");
  const [reset, setReset] = useState("month");
  const [err, setErr] = useState<string | null>(null);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    setErr(null);
    try {
      await adminApi.createMetric({ key, title, unit, reset_period: reset });
      setKey(""); setTitle(""); setUnit("");
      reload();
    } catch (x) {
      setErr(errMsg(x));
    }
  };
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); reload(); } catch (x) { setErr(errMsg(x)); }
  };

  return (
    <AdminShell title="Usage metrics">
      <p className="muted small admin-intro">Metered quantities (e.g. <code>leads</code>, <code>ai_requests</code>) that plans can put a limit on. Defining a metric doesn't limit anything until a plan sets a value for it.</p>
      <form className="admin-inline-form" onSubmit={add}>
        <input placeholder="key (snake_case)" value={key} onChange={(e) => setKey(e.target.value.toLowerCase())} />
        <input placeholder="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
        <input placeholder="Unit (optional)" value={unit} onChange={(e) => setUnit(e.target.value)} />
        <select value={reset} onChange={(e) => setReset(e.target.value)}>
          <option value="day">Resets daily</option>
          <option value="month">Resets monthly</option>
          <option value="never">Never resets</option>
        </select>
        <button type="submit" disabled={!KEY_RE.test(key) || !title.trim()}>Add metric</button>
      </form>
      {(error || err) && <p className="error">{error || err}</p>}
      {data && data.usage_metrics.length === 0 && <div className="empty-state"><h3>No usage metrics yet</h3></div>}
      {data && data.usage_metrics.length > 0 && (
        <table className="data-table static">
          <thead><tr><th>Key</th><th>Title</th><th>Unit</th><th>Reset</th><th>Active</th><th /></tr></thead>
          <tbody>
            {data.usage_metrics.map((m) => (
              <tr key={m.key}>
                <td><code>{m.key}</code></td>
                <td>{m.title}</td>
                <td className="muted">{m.unit || "—"}</td>
                <td>
                  <select value={m.reset_period} onChange={(e) => act(() => adminApi.updateMetric(m.key, { reset_period: e.target.value }))}>
                    <option value="day">Daily</option>
                    <option value="month">Monthly</option>
                    <option value="never">Never</option>
                  </select>
                </td>
                <td>
                  <input type="checkbox" checked={!!m.active} onChange={(e) => act(() => adminApi.updateMetric(m.key, { active: e.target.checked }))} />
                </td>
                <td>
                  <button className="ghost" onClick={() => { if (confirm(`Delete metric "${m.key}"? Plan limits and overrides on it are removed.`)) act(() => adminApi.deleteMetric(m.key)); }}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </AdminShell>
  );
}
