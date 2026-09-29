import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { adminApi, SUB_STATUSES } from "../../api";
import AdminShell, { errMsg, useLoad } from "../../AdminShell";
import { LimitRow } from "./AdminPlanEdit";

const PAGE = 50;

export function AdminWorkspaces() {
  const [offset, setOffset] = useState(0);
  const { data, error } = useLoad(() => adminApi.workspaces(offset, PAGE), [offset]);
  const plans = useLoad(() => adminApi.plans());
  const navigate = useNavigate();
  const planName = (id: string | null) => plans.data?.plans.find((p) => p.id === id)?.name ?? (id ? id : "—");

  return (
    <AdminShell title="Workspaces">
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <table className="data-table">
            <thead><tr><th>Name</th><th>Plan</th><th>Status</th><th>Created</th></tr></thead>
            <tbody>
              {data.workspaces.map((w) => (
                <tr key={w.id} onClick={() => navigate(`/admin/workspaces/${w.id}`)}>
                  <td>{w.name}</td>
                  <td>{planName(w.plan_id)}</td>
                  <td>{w.status ?? "none"}</td>
                  <td className="muted">{new Date(w.created_at).toLocaleDateString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pagination">
            <span className="muted small">{data.total} total</span>
            <button className="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Prev</button>
            <button className="ghost" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        </>
      )}
    </AdminShell>
  );
}

export function AdminWorkspaceDetail() {
  const { id = "" } = useParams();
  const ws = useLoad(() => adminApi.workspace(id), [id]);
  const plans = useLoad(() => adminApi.plans());
  const features = useLoad(() => adminApi.features());
  const metrics = useLoad(() => adminApi.metrics());
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null);
    setMsg(null);
    try { await fn(); setMsg(ok); ws.reload(); } catch (e) { setError(errMsg(e)); }
  };

  const d = ws.data;
  const sub = d?.subscription;
  const [planSel, setPlanSel] = useState<string | null>(null);
  const [statusSel, setStatusSel] = useState<string | null>(null);
  const planVal = planSel ?? sub?.plan_id ?? "";
  const statusVal = statusSel ?? sub?.status ?? "none";

  return (
    <AdminShell title="Workspace" actions={<Link to="/admin/workspaces" className="muted">← All workspaces</Link>}>
      <p className="faint small">{id}</p>
      {(ws.error || error) && <p className="error">{ws.error || error}</p>}
      {msg && <p className="muted small">{msg}</p>}
      {d && (
        <>
          <h2 className="admin-h2">Subscription</h2>
          <p className="muted small">Access follows this: only <em>trial</em> or <em>active</em> unlocks the plan's grants and the app.</p>
          <div className="admin-inline-form">
            <select value={planVal} onChange={(e) => setPlanSel(e.target.value)}>
              <option value="">No plan</option>
              {(plans.data?.plans ?? []).map((p) => <option key={p.id} value={p.id}>{p.name}{p.active ? "" : " (inactive)"}</option>)}
            </select>
            <select value={statusVal} onChange={(e) => setStatusSel(e.target.value)}>
              {SUB_STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <button onClick={() => run(async () => { await adminApi.setSubscription(id, planVal || null, statusVal); setPlanSel(null); setStatusSel(null); }, "Subscription saved.")}>Save</button>
          </div>

          <h2 className="admin-h2">Feature overrides</h2>
          <p className="muted small">Override wins over the plan. "Inherit" removes the override.</p>
          <table className="data-table static"><tbody>
            {(features.data?.features ?? []).map((f) => {
              const o = d.feature_overrides.find((x) => x.feature_key === f.key);
              const effective = d.entitlements.features[f.key];
              return (
                <tr key={f.key}>
                  <td>{f.title} <span className="faint small">{f.key}</span></td>
                  <td className="muted small" style={{ width: 130 }}>Effective: {effective === undefined ? "not granted" : effective ? "on" : "off"}</td>
                  <td style={{ width: 170 }}>
                    <select
                      value={o ? (o.enabled ? "on" : "off") : "inherit"}
                      onChange={(e) => {
                        const v = e.target.value;
                        run(() => (v === "inherit" ? adminApi.clearFeatureOverride(id, f.key) : adminApi.setFeatureOverride(id, f.key, v === "on", o?.note ?? "")), `Updated ${f.title}.`);
                      }}
                    >
                      <option value="inherit">Inherit from plan</option>
                      <option value="on">Force on</option>
                      <option value="off">Force off</option>
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody></table>

          <h2 className="admin-h2">Limit overrides</h2>
          <p className="muted small">"Not granted" here means <em>no override</em> (the plan's value, if any, applies).</p>
          <table className="data-table static"><tbody>
            {(metrics.data?.usage_metrics ?? []).map((m) => {
              const o = d.limit_overrides.find((x) => x.metric_key === m.key);
              return (
                <LimitRow
                  key={`${m.key}:${String(o?.limit_value)}`}
                  metric={m}
                  value={o ? o.limit_value : undefined}
                  onSet={(v) => run(() => adminApi.setLimitOverride(id, m.key, v, o?.note ?? ""), `Updated ${m.title}.`)}
                  onClear={() => run(() => adminApi.clearLimitOverride(id, m.key), `Cleared override for ${m.title}.`)}
                />
              );
            })}
          </tbody></table>

          <h2 className="admin-h2">Effective entitlements</h2>
          <pre className="admin-pre">{JSON.stringify(d.entitlements, null, 2)}</pre>
        </>
      )}
    </AdminShell>
  );
}
