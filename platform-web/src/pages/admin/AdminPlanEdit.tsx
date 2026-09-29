import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { adminApi, type AdminMetric, type AdminPlan } from "../../api";
import AdminShell, { errMsg, useLoad } from "../../AdminShell";

export default function AdminPlanEdit() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const plan = useLoad(() => adminApi.plan(id), [id]);
  const features = useLoad(() => adminApi.features());
  const metrics = useLoad(() => adminApi.metrics());
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null);
    setMsg(null);
    try {
      await fn();
      setMsg(ok);
      plan.reload();
    } catch (e) {
      setError(errMsg(e));
    }
  };

  const detail = plan.data;
  return (
    <AdminShell title={detail ? detail.plan.name : "Plan"} actions={<Link to="/admin/plans" className="muted">← All plans</Link>}>
      {(plan.error || error) && <p className="error">{plan.error || error}</p>}
      {msg && <p className="muted small">{msg}</p>}
      {detail && (
        <>
          <PlanForm
            key={detail.plan.updated_at}
            plan={detail.plan}
            onSave={(d) => run(() => adminApi.updatePlan(id, d), "Saved.")}
            onDelete={async () => {
              if (!confirm(`Delete plan "${detail.plan.name}"? Workspaces on it lose its grants.`)) return;
              try {
                await adminApi.deletePlan(id);
                navigate("/admin/plans");
              } catch (e) {
                setError(errMsg(e));
              }
            }}
          />

          <h2 className="admin-h2">Features</h2>
          <p className="muted small">Not set = not granted. Nothing is on by default.</p>
          <table className="data-table static">
            <tbody>
              {(features.data?.features ?? []).map((f) => {
                const v = detail.features[f.key];
                return (
                  <tr key={f.key}>
                    <td>
                      {f.title} <span className="faint small">{f.key}</span>
                    </td>
                    <td style={{ width: 180 }}>
                      <select
                        value={v === undefined ? "unset" : v ? "on" : "off"}
                        onChange={(e) => {
                          const val = e.target.value;
                          run(
                            () => (val === "unset" ? adminApi.clearPlanFeature(id, f.key) : adminApi.setPlanFeature(id, f.key, val === "on")),
                            `Updated ${f.title}.`,
                          );
                        }}
                      >
                        <option value="unset">Not granted</option>
                        <option value="on">Enabled</option>
                        <option value="off">Disabled</option>
                      </select>
                    </td>
                  </tr>
                );
              })}
              {features.data?.features.length === 0 && (
                <tr><td className="faint">No features defined yet — add some under Features.</td></tr>
              )}
            </tbody>
          </table>

          <h2 className="admin-h2">Usage limits</h2>
          <p className="muted small">Not set = not granted. "Unlimited" is an explicit choice; 0 blocks the metric.</p>
          <table className="data-table static">
            <tbody>
              {(metrics.data?.usage_metrics ?? []).map((m) => (
                <LimitRow
                  key={`${m.key}:${String(detail.limits[m.key])}`}
                  metric={m}
                  value={detail.limits[m.key]}
                  onSet={(v) => run(() => adminApi.setPlanLimit(id, m.key, v), `Updated ${m.title}.`)}
                  onClear={() => run(() => adminApi.clearPlanLimit(id, m.key), `Cleared ${m.title}.`)}
                />
              ))}
              {metrics.data?.usage_metrics.length === 0 && (
                <tr><td className="faint">No usage metrics defined yet — add some under Usage metrics.</td></tr>
              )}
            </tbody>
          </table>
        </>
      )}
    </AdminShell>
  );
}

function PlanForm({ plan, onSave, onDelete }: { plan: AdminPlan; onSave: (d: Partial<AdminPlan>) => void; onDelete: () => void }) {
  const [f, setF] = useState({
    name: plan.name,
    description: plan.description,
    price_display: plan.price_display ?? "",
    billing_period: plan.billing_period,
    trial_days: String(plan.trial_days),
    razorpay_plan_id: plan.razorpay_plan_id ?? "",
    billing_cycles: plan.billing_cycles ? String(plan.billing_cycles) : "",
    visible: plan.visible,
    active: plan.active,
  });
  return (
    <form
      className="admin-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({
          name: f.name,
          description: f.description,
          price_display: f.price_display.trim() ? f.price_display : null,
          billing_period: f.billing_period,
          trial_days: Number(f.trial_days) || 0,
          razorpay_plan_id: f.razorpay_plan_id.trim() || null,
          billing_cycles: f.billing_cycles.trim() ? Number(f.billing_cycles) : null,
          visible: f.visible,
          active: f.active,
        });
      }}
    >
      <div className="modal-grid">
        <label>
          Name
          <input required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
        </label>
        <label>
          Price shown publicly (free text; blank = "Contact us")
          <input value={f.price_display} onChange={(e) => setF({ ...f, price_display: e.target.value })} maxLength={80} />
        </label>
        <label>
          Billing period
          <select value={f.billing_period} onChange={(e) => setF({ ...f, billing_period: e.target.value as AdminPlan["billing_period"] })}>
            <option value="month">Monthly</option>
            <option value="year">Yearly</option>
            <option value="lifetime">One-time</option>
            <option value="custom">Custom</option>
          </select>
        </label>
        <label>
          Trial days
          <input type="number" min={0} step={1} value={f.trial_days} onChange={(e) => setF({ ...f, trial_days: e.target.value })} />
        </label>
        <label>
          Razorpay plan id (plan_XXXX, created in your Razorpay dashboard — the amount lives there)
          <input value={f.razorpay_plan_id} onChange={(e) => setF({ ...f, razorpay_plan_id: e.target.value })} placeholder="blank = no online checkout" />
        </label>
        <label>
          Billing cycles per subscription (Razorpay total_count)
          <input type="number" min={1} step={1} value={f.billing_cycles} onChange={(e) => setF({ ...f, billing_cycles: e.target.value })} />
        </label>
      </div>
      <label>
        Description
        <textarea rows={2} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />
      </label>
      <div className="admin-checks">
        <label><input type="checkbox" checked={f.visible} onChange={(e) => setF({ ...f, visible: e.target.checked })} /> Show on public pricing page</label>
        <label><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} /> Can be assigned to workspaces</label>
      </div>
      <div className="modal-actions" style={{ justifyContent: "space-between" }}>
        <button type="button" className="ghost" onClick={onDelete}>Delete plan</button>
        <button type="submit">Save plan</button>
      </div>
    </form>
  );
}

export function LimitRow({
  metric,
  value,
  onSet,
  onClear,
}: {
  metric: AdminMetric;
  value: number | null | undefined;
  onSet: (v: number | null) => void;
  onClear: () => void;
}) {
  const mode = value === undefined ? "unset" : value === null ? "unlimited" : "limit";
  const [num, setNum] = useState(typeof value === "number" ? String(value) : "");
  return (
    <tr>
      <td>
        {metric.title} <span className="faint small">{metric.key}{metric.unit ? ` · ${metric.unit}` : ""} · resets {metric.reset_period}</span>
      </td>
      <td style={{ width: 340 }}>
        <div className="limit-controls">
          <select
            value={mode}
            onChange={(e) => {
              const m = e.target.value;
              if (m === "unset") onClear();
              else if (m === "unlimited") onSet(null);
              else onSet(Number(num) >= 0 && num !== "" ? Number(num) : 0);
            }}
          >
            <option value="unset">Not granted</option>
            <option value="unlimited">Unlimited</option>
            <option value="limit">Limit…</option>
          </select>
          {mode === "limit" && (
            <>
              <input type="number" min={0} step={1} value={num} onChange={(e) => setNum(e.target.value)} style={{ width: 100 }} />
              <button className="ghost" disabled={num === "" || Number(num) < 0 || !Number.isInteger(Number(num))} onClick={() => onSet(Number(num))}>
                Set
              </button>
            </>
          )}
        </div>
      </td>
    </tr>
  );
}
