import { useRef, useState, type KeyboardEvent } from "react";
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
  const { user } = useAuth();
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

        <div className="stat-row">
          <div className="stat-cell">
            <div className="stat-value num">0</div>
            <div className="stat-label">Leads</div>
            <div className="stat-empty">Find your first ones</div>
          </div>
          <div className="stat-cell">
            <div className="stat-value num">0</div>
            <div className="stat-label">Campaigns</div>
            <div className="stat-empty">Not built yet</div>
          </div>
          <div className="stat-cell">
            <div className="stat-value num">—</div>
            <div className="stat-label">Revenue</div>
            <div className="stat-empty">Not built yet</div>
          </div>
        </div>
      </div>
    </AppShell>
  );
}
