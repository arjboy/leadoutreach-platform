import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { PIPELINES, wsApi, type Rec } from "../api";
import { useAuth } from "../AuthContext";
import AppShell from "../AppShell";

const QUICK_ACTIONS = [
  { label: "Find leads", prompt: "Find " },
  { label: "Create campaign", prompt: "Create a campaign for " },
  { label: "Analyze", prompt: "Analyze " },
];

function greeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 18) return "Good afternoon";
  return "Good evening";
}

export default function Home() {
  const { user, workspace } = useAuth();
  const [stats, setStats] = useState<Rec | null>(null);
  useEffect(() => {
    if (!workspace) return;
    // Real numbers from the workspace's own data; if analytics is locked or fails, the tiles show "—" rather than zeros.
    wsApi.get(workspace.id, "analytics?days=30").then(setStats).catch(() => setStats(null));
  }, [workspace]);
  const [value, setValue] = useState("");
  const [note, setNote] = useState(false);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const firstName = (user?.name || user?.email || "").split(/\s+/)[0];

  const autoGrow = () => {
    const ta = taRef.current;
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.min(ta.scrollHeight, 160)}px`;
  };

  const submit = () => {
    if (!value.trim()) return;
    setNote(true);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  return (
    <AppShell>
      <div className="home">
        <h1 className="home-greeting">
          {greeting()}
          {firstName ? <>, {firstName}</> : ""}. <span className="accent">What are you looking to accomplish?</span>
        </h1>

        <div className="ai-input-shell">
          <div className="ai-input-row">
            <span className="ai-spark">✦</span>
            <textarea
              ref={taRef}
              rows={2}
              placeholder="Find 100 restaurants in Bhopal that could benefit from better digital marketing…"
              value={value}
              onChange={(e) => {
                setValue(e.target.value);
                setNote(false);
                autoGrow();
              }}
              onKeyDown={onKeyDown}
            />
            <button className="ai-submit" onClick={submit} aria-label="Send" disabled={!value.trim()}>
              →
            </button>
          </div>
        </div>

        {note && (
          <p className="ai-note">
            The AI assistant isn't connected yet — it's a later build phase. Lead discovery, CRM, campaigns and
            everything it will operate on need to exist first. Your request wasn't sent anywhere.
          </p>
        )}

        <div className="quick-actions">
          {QUICK_ACTIONS.map((a) => (
            <button key={a.label} className="quick-action" onClick={() => setValue(a.prompt)}>
              {a.label}
            </button>
          ))}
        </div>

        <DashStats stats={stats} />
      </div>
    </AppShell>
  );
}

function DashStats({ stats }: { stats: Rec | null }) {
  const pipeline: Rec[] = stats?.pipeline ?? [];
  const count = (p: string) => Number(pipeline.find((x) => x.pipeline === p)?.count ?? 0);
  const total = Number(stats?.totals?.leads ?? 0);
  const engaged = ["replied", "interested", "qualified", "meeting", "proposal", "won"].reduce((a, p) => a + count(p), 0);
  const contacted = total - count("new");
  // Fill every day in the window (a day with no new leads is a real zero, not a gap).
  const byDay = new Map<string, number>((stats?.leads_per_day ?? []).map((d: Rec) => [String(d.day), Number(d.count)]));
  const day: Rec[] = stats
    ? Array.from({ length: stats.days }, (_, i) => {
        const key = new Date(Date.now() - (stats.days - 1 - i) * 86400000).toISOString().slice(0, 10);
        return { day: key, count: byDay.get(key) ?? 0 };
      })
    : [];
  const week = day.filter((d) => Date.parse(d.day) >= Date.now() - 7 * 86400000).reduce((a, d) => a + Number(d.count), 0);
  const dash = (v: number | string) => (stats ? v : "—");
  const max = Math.max(1, ...day.map((d) => Number(d.count)));
  const pts = day.map((d, i) => `${day.length > 1 ? (i / (day.length - 1)) * 300 : 150},${58 - (Number(d.count) / max) * 52}`).join(" ");
  const ordered = PIPELINES.map((p) => pipeline.find((x) => x.pipeline === p)).filter(Boolean) as Rec[];
  const maxStage = Math.max(1, ...ordered.map((x) => Number(x.count)));
  return (
    <>
      <div className="stat-row four">
        <div className="stat-cell"><div className="stat-value num">{dash(total)}</div><div className="stat-label">Total leads</div><div className="stat-empty">{stats ? `${week} new this week` : "Unavailable"}</div></div>
        <div className="stat-cell"><div className="stat-value num">{dash(contacted)}</div><div className="stat-label">Contacted</div><div className="stat-empty">{stats && total ? `${Math.round((contacted / total) * 100)}% of leads` : "\u00a0"}</div></div>
        <div className="stat-cell"><div className="stat-value num">{dash(engaged)}</div><div className="stat-label">Replied or further</div><div className="stat-empty">{stats && contacted ? `${Math.round((engaged / contacted) * 100)}% of contacted` : "\u00a0"}</div></div>
        <div className="stat-cell"><div className="stat-value num">{dash(Number(stats?.totals?.won ?? 0))}</div><div className="stat-label">Won</div><div className="stat-empty">{stats ? `Deal value ${Number(stats.totals.won_value ?? 0).toLocaleString()}` : "\u00a0"}</div></div>
      </div>
      {stats && (
        <div className="home-panels">
          <div className="home-panel">
            <div className="home-panel-title">Leads added · last {stats.days} days</div>
            {day.length > 1 ? (
              <svg viewBox="0 0 300 64" className="home-spark" preserveAspectRatio="none"><defs><linearGradient id="hs" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stopColor="var(--gold)" stopOpacity=".28" /><stop offset="1" stopColor="var(--gold)" stopOpacity="0" /></linearGradient></defs>
                <polygon points={`0,64 ${pts} 300,64`} fill="url(#hs)" />
                <polyline points={pts} fill="none" stroke="var(--gold)" strokeWidth="2" vectorEffect="non-scaling-stroke" /></svg>
            ) : <p className="faint small">Not enough data yet.</p>}
          </div>
          <div className="home-panel pipeline-panel">
            <div className="home-panel-title">Pipeline</div>
            {ordered.length === 0 ? <p className="faint small">No leads yet.</p> : ordered.map((p) => (
              <div className="bar-row" key={p.pipeline}>
                <span className="bar-label">{p.pipeline}</span>
                <span className="bar" style={{ width: `${(Number(p.count) / maxStage) * 100}%` }} />
                <span className="num small">{p.count}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  );
}
