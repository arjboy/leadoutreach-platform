import { useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import AppShell from "../AppShell";
import { useAuth } from "../AuthContext";
import { api, ApiError, PIPELINES, type ImportLeadsResponse, type Lead, type Pipeline } from "../api";
import { useDebouncedValue } from "../useDebouncedValue";

const PAGE_SIZE = 25;

function pipelineDotClass(p: Pipeline): string {
  if (p === "won" || p === "qualified") return "pipeline-dot good";
  if (p === "lost") return "pipeline-dot bad";
  return "pipeline-dot";
}

function formatDate(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleDateString();
}

export default function Leads() {
  const { workspaces } = useAuth();
  const workspaceId = workspaces[0]?.id;
  const navigate = useNavigate();

  const [leads, setLeads] = useState<Lead[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [pipelineFilter, setPipelineFilter] = useState<Pipeline | "">("");
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 300);
  const [offset, setOffset] = useState(0);

  const [showAddModal, setShowAddModal] = useState(false);
  const [showImportModal, setShowImportModal] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    if (!workspaceId) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .listLeads(workspaceId, {
        pipeline: pipelineFilter || undefined,
        q: debouncedSearch || undefined,
        limit: PAGE_SIZE,
        offset,
      })
      .then((res) => {
        if (cancelled) return;
        setLeads(res.leads);
        setTotal(res.total);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof ApiError ? err.message : "Failed to load leads.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, pipelineFilter, debouncedSearch, offset, refreshKey]);

  const reload = () => setRefreshKey((k) => k + 1);

  if (!workspaceId) {
    return (
      <AppShell>
        <div className="app-main">
          <p className="muted">No workspace found for this account.</p>
        </div>
      </AppShell>
    );
  }

  const hasFilters = Boolean(pipelineFilter || debouncedSearch);
  const isEmpty = !loading && !error && leads.length === 0;

  return (
    <AppShell>
      <div className="app-main">
        <div className="page-header">
          <h1>Leads</h1>
          <div className="actions">
            <button className="ghost" onClick={() => setShowImportModal(true)}>
              Import CSV
            </button>
            <button onClick={() => setShowAddModal(true)}>Add lead</button>
          </div>
        </div>

        <div className="toolbar">
          <select
            value={pipelineFilter}
            onChange={(e) => {
              setPipelineFilter(e.target.value as Pipeline | "");
              setOffset(0);
            }}
          >
            <option value="">All stages</option>
            {PIPELINES.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
          <input
            type="text"
            placeholder="Search name, company, city, niche…"
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setOffset(0);
            }}
          />
        </div>

        {loading && <p className="muted">Loading…</p>}
        {error && <p className="error">{error}</p>}

        {isEmpty && !hasFilters && (
          <div className="empty-state">
            <h3>No leads yet</h3>
            <p className="muted">Add your first lead manually, or import a CSV list.</p>
            <div className="actions">
              <button onClick={() => setShowAddModal(true)}>Add lead</button>
              <button className="ghost" onClick={() => setShowImportModal(true)}>
                Import CSV
              </button>
            </div>
          </div>
        )}

        {isEmpty && hasFilters && (
          <div className="empty-state">
            <h3>No leads match these filters</h3>
            <p className="muted">Try a different search term or pipeline stage.</p>
          </div>
        )}

        {!loading && !error && leads.length > 0 && (
          <>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Company</th>
                  <th>Phone</th>
                  <th>Pipeline</th>
                  <th>City</th>
                  <th>Rating</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {leads.map((lead) => (
                  <tr key={lead.id} onClick={() => navigate(`/leads/${lead.id}`)}>
                    <td>{lead.name}</td>
                    <td>{lead.company || <span className="faint">—</span>}</td>
                    <td>{lead.phone || <span className="faint">—</span>}</td>
                    <td>
                      <span className="pipeline-badge">
                        <span className={pipelineDotClass(lead.pipeline)} />
                        {lead.pipeline}
                      </span>
                    </td>
                    <td>{lead.city || <span className="faint">—</span>}</td>
                    <td>{lead.rating ?? <span className="faint">—</span>}</td>
                    <td className="small muted">{formatDate(lead.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div className="pagination">
              <span className="small muted">
                {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
              </span>
              <button className="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                Previous
              </button>
              <button className="ghost" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                Next
              </button>
            </div>
          </>
        )}
      </div>

      {showAddModal && (
        <AddLeadModal
          workspaceId={workspaceId}
          onClose={() => setShowAddModal(false)}
          onCreated={() => {
            setShowAddModal(false);
            setOffset(0);
            reload();
          }}
        />
      )}

      {showImportModal && (
        <ImportCsvModal
          workspaceId={workspaceId}
          onClose={() => setShowImportModal(false)}
          onImported={() => {
            setOffset(0);
            reload();
          }}
        />
      )}
    </AppShell>
  );
}

function AddLeadModal({
  workspaceId,
  onClose,
  onCreated,
}: {
  workspaceId: string;
  onClose: () => void;
  onCreated: () => void;
}) {
  const [name, setName] = useState("");
  const [company, setCompany] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [website, setWebsite] = useState("");
  const [address, setAddress] = useState("");
  const [city, setCity] = useState("");
  const [niche, setNiche] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await api.createLead(workspaceId, {
        name: name.trim(),
        company: company.trim() || undefined,
        phone: phone.trim() || undefined,
        email: email.trim() || undefined,
        website: website.trim() || undefined,
        address: address.trim() || undefined,
        city: city.trim() || undefined,
        niche: niche.trim() || undefined,
      });
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create lead.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h2>Add lead</h2>
        <label>
          Name *
          <input value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
        </label>
        <div className="modal-grid">
          <label>
            Company
            <input value={company} onChange={(e) => setCompany(e.target.value)} />
          </label>
          <label>
            Phone
            <input value={phone} onChange={(e) => setPhone(e.target.value)} />
          </label>
          <label>
            Email
            <input value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label>
            Website
            <input value={website} onChange={(e) => setWebsite(e.target.value)} />
          </label>
          <label>
            City
            <input value={city} onChange={(e) => setCity(e.target.value)} />
          </label>
          <label>
            Niche
            <input value={niche} onChange={(e) => setNiche(e.target.value)} />
          </label>
        </div>
        <label>
          Address
          <input value={address} onChange={(e) => setAddress(e.target.value)} />
        </label>
        {error && <p className="error">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="ghost" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" disabled={busy || !name.trim()}>
            {busy ? "Adding…" : "Add lead"}
          </button>
        </div>
      </form>
    </div>
  );
}

function ImportCsvModal({
  workspaceId,
  onClose,
  onImported,
}: {
  workspaceId: string;
  onClose: () => void;
  onImported: () => void;
}) {
  const [fileName, setFileName] = useState<string | null>(null);
  const [csvText, setCsvText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ImportLeadsResponse | null>(null);

  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setResult(null);
    setError(null);
    try {
      const text = await file.text();
      setCsvText(text);
    } catch {
      setError("Could not read that file.");
      setCsvText(null);
    }
  };

  const submit = async () => {
    if (!csvText) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.importLeadsCsv(workspaceId, csvText);
      setResult(res);
      onImported();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Import failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h2>Import CSV</h2>
        <p className="muted small">
          The file needs a header row with a <strong>name</strong> column. Optional columns: company, phone, email,
          website, address, city, niche, rating, reviews, notes.
        </p>
        <input type="file" accept=".csv" onChange={onFile} />
        {fileName && <p className="small muted">Selected: {fileName}</p>}
        {error && <p className="error">{error}</p>}
        {result && (
          <div className="small">
            <p>
              Imported <strong>{result.imported}</strong>, skipped <strong>{result.skipped}</strong>.
            </p>
            {result.errors.length > 0 && (
              <ul className="csv-errors">
                {result.errors.map((e, i) => (
                  <li key={i}>
                    Row {e.row}: {e.reason}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        <div className="modal-actions">
          <button type="button" className="ghost" onClick={onClose}>
            {result ? "Close" : "Cancel"}
          </button>
          {!result && (
            <button type="button" disabled={!csvText || busy} onClick={submit}>
              {busy ? "Importing…" : "Import"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
