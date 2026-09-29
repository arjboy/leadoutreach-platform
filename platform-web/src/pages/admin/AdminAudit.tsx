import { useState } from "react";
import { adminApi } from "../../api";
import AdminShell, { useLoad } from "../../AdminShell";

const PAGE = 50;

export default function AdminAudit() {
  const [offset, setOffset] = useState(0);
  const { data, error } = useLoad(() => adminApi.audit(offset, PAGE), [offset]);
  return (
    <AdminShell title="Audit log">
      {error && <p className="error">{error}</p>}
      {data && data.audit.length === 0 && <div className="empty-state"><h3>No admin actions recorded yet</h3></div>}
      {data && data.audit.length > 0 && (
        <>
          <table className="data-table static">
            <thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
            <tbody>
              {data.audit.map((a) => (
                <tr key={a.id}>
                  <td className="muted small" style={{ whiteSpace: "nowrap" }}>{new Date(a.ts).toLocaleString()}</td>
                  <td>{a.actor?.email ?? <span className="faint">deleted user</span>}</td>
                  <td><code>{a.action}</code></td>
                  <td className="small">{a.target}</td>
                  <td className="muted small admin-detail">{a.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="pagination">
            <span className="muted small">{data.total} entries</span>
            <button className="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Prev</button>
            <button className="ghost" disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        </>
      )}
    </AdminShell>
  );
}
