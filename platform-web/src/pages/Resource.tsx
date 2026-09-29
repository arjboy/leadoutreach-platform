import { useEffect, useState, type FormEvent } from "react";
import { wsApi, type Rec } from "../api";
import { errText, Notice, Page, useWs } from "../PageBits";

export interface FieldDef {
  name: string;
  label: string;
  type?: "text" | "textarea" | "select" | "datetime";
  options?: string[];
  required?: boolean;
  /** Show as a table column. */
  column?: boolean;
}

/** Generic list + create/edit/delete page over a crudRouter endpoint. */
export default function Resource({
  title,
  path,
  fields,
  banner,
  extra,
}: {
  title: string;
  path: string;
  fields: FieldDef[];
  banner?: string;
  extra?: (row: Rec, reload: () => void) => React.ReactNode;
}) {
  const ws = useWs();
  const [items, setItems] = useState<Rec[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<Rec | "new" | null>(null);
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);

  useEffect(() => {
    if (!ws) return;
    let live = true;
    wsApi
      .get<{ items: Rec[] }>(ws, path)
      .then((r) => live && (setItems(r.items), setError(null)))
      .catch((e) => live && setError(errText(e)));
    return () => {
      live = false;
    };
  }, [ws, path, tick]);

  const cols = fields.filter((f) => f.column);
  return (
    <Page title={title} actions={<button onClick={() => setEditing("new")}>New</button>}>
      {banner && <Notice>{banner}</Notice>}
      {error && <p className="error">{error}</p>}
      {items && items.length === 0 && (
        <div className="empty-state">
          <h3>Nothing here yet</h3>
        </div>
      )}
      {items && items.length > 0 && (
        <table className="data-table">
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c.name}>{c.label}</th>
              ))}
              <th />
            </tr>
          </thead>
          <tbody>
            {items.map((row) => (
              <tr key={row.id} onClick={() => setEditing(row)}>
                {cols.map((c) => (
                  <td key={c.name}>{String(row[c.name] ?? "").slice(0, 80)}</td>
                ))}
                <td onClick={(e) => e.stopPropagation()}>{extra?.(row, reload)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {editing && (
        <EditModal
          title={title}
          fields={fields}
          initial={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
          onSave={async (data) => {
            if (editing === "new") await wsApi.post(ws, path, data);
            else await wsApi.put(ws, `${path}/${editing.id}`, data);
            setEditing(null);
            reload();
          }}
          onDelete={
            editing === "new"
              ? undefined
              : async () => {
                  if (!confirm("Delete this?")) return;
                  await wsApi.del(ws, `${path}/${editing.id}`);
                  setEditing(null);
                  reload();
                }
          }
        />
      )}
    </Page>
  );
}

function EditModal({
  title,
  fields,
  initial,
  onClose,
  onSave,
  onDelete,
}: {
  title: string;
  fields: FieldDef[];
  initial: Rec | null;
  onClose: () => void;
  onSave: (d: Rec) => Promise<void>;
  onDelete?: () => Promise<void>;
}) {
  const [f, setF] = useState<Rec>(() => Object.fromEntries(fields.map((x) => [x.name, initial?.[x.name] ?? (x.type === "select" ? x.options?.[0] : "")])));
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      const data: Rec = {};
      for (const x of fields) data[x.name] = x.type === "datetime" ? (f[x.name] ? new Date(f[x.name]).toISOString() : null) : f[x.name];
      await onSave(data);
    } catch (x) {
      setErr(errText(x));
      setBusy(false);
    }
  };
  return (
    <div className="modal-overlay" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h2>{initial ? "Edit" : "New"} — {title}</h2>
        {fields.map((x) => (
          <label key={x.name}>
            {x.label}
            {x.type === "textarea" ? (
              <textarea rows={5} value={f[x.name]} onChange={(e) => setF({ ...f, [x.name]: e.target.value })} required={x.required} />
            ) : x.type === "select" ? (
              <select value={f[x.name]} onChange={(e) => setF({ ...f, [x.name]: e.target.value })}>
                {x.options?.map((o) => (
                  <option key={o}>{o}</option>
                ))}
              </select>
            ) : x.type === "datetime" ? (
              <input type="datetime-local" value={f[x.name] ? String(f[x.name]).slice(0, 16) : ""} onChange={(e) => setF({ ...f, [x.name]: e.target.value })} />
            ) : (
              <input value={f[x.name]} onChange={(e) => setF({ ...f, [x.name]: e.target.value })} required={x.required} />
            )}
          </label>
        ))}
        {err && <p className="error">{err}</p>}
        <div className="modal-actions" style={{ justifyContent: "space-between" }}>
          {onDelete ? (
            <button type="button" className="ghost" onClick={onDelete}>
              Delete
            </button>
          ) : (
            <span />
          )}
          <span style={{ display: "flex", gap: 10 }}>
            <button type="button" className="ghost" onClick={onClose}>
              Cancel
            </button>
            <button type="submit" disabled={busy}>
              Save
            </button>
          </span>
        </div>
      </form>
    </div>
  );
}
