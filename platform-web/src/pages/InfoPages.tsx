import { useEffect, useState } from "react";
import { wsApi, type Rec } from "../api";
import { Page, useWs } from "../PageBits";

export function IntegrationsPage() {
  const ws = useWs();
  const [items, setItems] = useState<Rec[]>([]);
  useEffect(() => { if (ws) wsApi.get<{ items: Rec[] }>(ws, "settings/integrations").then((r) => setItems(r.items)); }, [ws]);
  return (
    <Page title="Integrations">
      <table className="data-table static">
        <thead><tr><th>Integration</th><th>Status</th><th>Notes</th></tr></thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.key}>
              <td>{i.title}</td>
              <td>{String(i.status).replace(/_/g, " ")}</td>
              <td className="muted small">{i.note ?? (i.providers?.length ? i.providers.join(", ") : "Add a key in Settings → AI.")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Page>
  );
}

export function DesktopPage() {
  return (
    <Page title="Desktop app">
      <p className="muted" style={{ maxWidth: 620 }}>
        The LeadOutreach desktop app (Google Business lead scraping + outreach) is a separate product with its own licensing. Manage your license and download it from its own site.
      </p>
      <p style={{ marginTop: 16 }}>
        <a className="cta" href="https://leadgen-license.leadgen-license-worker.workers.dev/" target="_blank" rel="noreferrer">Open the desktop app site</a>
      </p>
    </Page>
  );
}
