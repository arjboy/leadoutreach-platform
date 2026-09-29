import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { adminApi, type AdminPlan } from "../../api";
import AdminShell, { errMsg, useLoad } from "../../AdminShell";

export default function AdminPlans() {
  const { data, error, reload } = useLoad(() => adminApi.plans());
  const [creating, setCreating] = useState(false);
  const navigate = useNavigate();

  return (
    <AdminShell title="Plans" actions={<button onClick={() => setCreating(true)}>New plan</button>}>
      {error && <p className="error">{error}</p>}
      {data && data.plans.length === 0 && (
        <div className="empty-state">
          <h3>No plans yet</h3>
          <p className="muted">Nothing is hardcoded — create the first plan, then grant it features and limits.</p>
        </div>
      )}
      {data && data.plans.length > 0 && (
        <table className="data-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Price shown</th>
              <th>Billing</th>
              <th>Trial</th>
              <th>Public</th>
              <th>Assignable</th>
            </tr>
          </thead>
          <tbody>
            {data.plans.map((p) => (
              <tr key={p.id} onClick={() => navigate(`/admin/plans/${p.id}`)}>
                <td>{p.name}</td>
                <td>{p.price_display ?? <span className="faint">Contact us</span>}</td>
                <td>{p.billing_period}</td>
                <td className="num">{p.trial_days ? `${p.trial_days}d` : "—"}</td>
                <td>{p.visible ? "Yes" : "Hidden"}</td>
                <td>{p.active ? "Yes" : "No"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {creating && (
        <PlanModal
          onClose={() => setCreating(false)}
          onSaved={(p) => {
            setCreating(false);
            reload();
            navigate(`/admin/plans/${p.id}`);
          }}
        />
      )}
    </AdminShell>
  );
}

function PlanModal({ onClose, onSaved }: { onClose: () => void; onSaved: (p: AdminPlan) => void }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onSaved(await adminApi.createPlan({ name }));
    } catch (err) {
      setError(errMsg(err));
      setBusy(false);
    }
  };
  return (
    <div className="modal-overlay" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h2>New plan</h2>
        <p className="muted small">Price, features and limits are set on the next screen.</p>
        <label>
          Name
          <input required autoFocus value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {error && <p className="error">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="ghost" onClick={onClose}>Cancel</button>
          <button type="submit" disabled={busy || !name.trim()}>Create</button>
        </div>
      </form>
    </div>
  );
}
