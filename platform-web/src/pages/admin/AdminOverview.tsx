import { useState } from "react";
import { adminApi, type Rec } from "../../api";
import AdminShell, { errMsg, useLoad } from "../../AdminShell";
import { useAuth } from "../../AuthContext";

export function AdminOverview() {
  const { data, error } = useLoad(() => adminApi.overview());
  const stat = (label: string, v: unknown) => (
    <div className="stat-cell"><div className="stat-value num">{String(v)}</div><div className="stat-label">{label}</div></div>
  );
  return (
    <AdminShell title="Overview">
      {error && <p className="error">{error}</p>}
      {data && (
        <>
          <div className="stat-row" style={{ marginTop: 0 }}>
            {stat("Users", data.users)}{stat("Workspaces", data.workspaces)}{stat("Onboarded", data.onboarded_workspaces)}
          </div>
          <div className="stat-row">
            {stat("Leads", data.leads)}{stat("Plans", data.plans)}{stat("Admins", data.admins)}
          </div>
          <h2 className="admin-h2">Workspaces by subscription status</h2>
          <table className="data-table static"><tbody>
            {data.workspaces_by_subscription_status.map((r: Rec) => <tr key={r.status}><td>{r.status}</td><td className="num">{r.count}</td></tr>)}
          </tbody></table>
        </>
      )}
    </AdminShell>
  );
}

export function AdminUsers() {
  const { user: me } = useAuth();
  const [q, setQ] = useState("");
  const [applied, setApplied] = useState("");
  const [offset, setOffset] = useState(0);
  const { data, error, reload } = useLoad(() => adminApi.users(applied, offset), [applied, offset]);
  const [err, setErr] = useState<string | null>(null);
  const setRole = async (id: string, role: string) => {
    setErr(null);
    try { await adminApi.setUserRole(id, role); reload(); } catch (e) { setErr(errMsg(e)); }
  };
  return (
    <AdminShell title="Users">
      <form className="admin-inline-form" onSubmit={(e) => { e.preventDefault(); setOffset(0); setApplied(q); }}>
        <input placeholder="Search name or email" value={q} onChange={(e) => setQ(e.target.value)} />
        <button type="submit">Search</button>
      </form>
      {(error || err) && <p className="error">{error || err}</p>}
      {data && (
        <>
          <table className="data-table static">
            <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Verified</th><th>Joined</th></tr></thead>
            <tbody>
              {data.users.map((u: Rec) => (
                <tr key={u.id}>
                  <td>{u.name}</td><td>{u.email}</td>
                  <td>
                    {me?.role === "super_admin" && u.id !== me.id ? (
                      <select value={u.role} onChange={(e) => setRole(u.id, e.target.value)}>
                        <option value="user">user</option><option value="admin">admin</option><option value="super_admin">super_admin</option>
                      </select>
                    ) : u.role}
                  </td>
                  <td>{u.email_verified ? "yes" : "no"}</td>
                  <td className="muted small">{new Date(u.created_at).toLocaleDateString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pagination">
            <span className="muted small">{data.total} total</span>
            <button className="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 50))}>Prev</button>
            <button className="ghost" disabled={offset + 50 >= data.total} onClick={() => setOffset(offset + 50)}>Next</button>
          </div>
        </>
      )}
    </AdminShell>
  );
}
