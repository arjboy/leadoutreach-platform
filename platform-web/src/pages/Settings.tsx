import { useEffect, useState, type FormEvent } from "react";
import { api, authApi, GOALS, wsApi, type Rec } from "../api";
import { useAuth } from "../AuthContext";
import { errText, Notice, Page, useWs } from "../PageBits";

const TABS = ["Account", "Business", "Brand", "AI", "Notifications", "Team", "Billing"] as const;
type Tab = (typeof TABS)[number];

export default function Settings() {
  const [tab, setTab] = useState<Tab>("Account");
  return (
    <Page title="Settings">
      <div className="tabs">
        {TABS.map((t) => (
          <button key={t} className={`tab${tab === t ? " on" : ""}`} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "Account" && <AccountTab />}
      {tab === "Business" && <BusinessTab />}
      {tab === "Brand" && <BrandTab />}
      {tab === "AI" && <AiTab />}
      {tab === "Notifications" && <NotificationsTab />}
      {tab === "Team" && <TeamTab />}
      {tab === "Billing" && <BillingTab />}
    </Page>
  );
}

function useMsg() {
  const [msg, setMsg] = useState<{ text: string; bad: boolean } | null>(null);
  const el = msg && <p className={msg.bad ? "error" : "muted small"}>{msg.text}</p>;
  return { el, ok: (t: string) => setMsg({ text: t, bad: false }), fail: (e: unknown) => setMsg({ text: errText(e), bad: true }), clear: () => setMsg(null) };
}

function AccountTab() {
  const { user, refresh } = useAuth();
  const [name, setName] = useState(user?.name ?? "");
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const m = useMsg();
  const saveName = async (e: FormEvent) => { e.preventDefault(); try { await authApi.updateAccount(name); await refresh(); m.ok("Saved."); } catch (x) { m.fail(x); } };
  const savePw = async (e: FormEvent) => { e.preventDefault(); try { await authApi.changePassword(cur, next); setCur(""); setNext(""); m.ok("Password changed. Other devices were signed out."); } catch (x) { m.fail(x); } };
  return (
    <div className="admin-form">
      <form onSubmit={saveName} className="admin-inline-form">
        <label>Name<input value={name} onChange={(e) => setName(e.target.value)} /></label>
        <button type="submit">Save name</button>
      </form>
      <p className="muted small">Email: {user?.email} {user?.emailVerified ? "(verified)" : "(not verified — email verification can't be delivered until an email provider is configured)"}</p>
      <form onSubmit={savePw} className="admin-inline-form">
        <input type="password" placeholder="Current password" value={cur} onChange={(e) => setCur(e.target.value)} required autoComplete="current-password" />
        <input type="password" placeholder="New password (8+ chars)" value={next} onChange={(e) => setNext(e.target.value)} required minLength={8} autoComplete="new-password" />
        <button type="submit">Change password</button>
      </form>
      {m.el}
    </div>
  );
}

function BusinessTab() {
  const ws = useWs();
  const { refresh } = useAuth();
  const [f, setF] = useState({ business_name: "", industry: "", location: "", offering: "" });
  const [goals, setGoals] = useState<string[]>([]);
  const m = useMsg();
  useEffect(() => { if (ws) api.getOnboarding(ws).then((p) => { setF({ business_name: p.business_name, industry: p.industry, location: p.location, offering: p.offering }); setGoals(p.goals); }); }, [ws]);
  const save = async (e: FormEvent) => { e.preventDefault(); try { await api.saveOnboarding(ws, { ...f, goals }); await refresh(); m.ok("Saved."); } catch (x) { m.fail(x); } };
  return (
    <form className="admin-form" onSubmit={save}>
      {(["business_name", "industry", "location"] as const).map((k) => (
        <label key={k}>{k.replace("_", " ")}<input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></label>
      ))}
      <label>What you offer<textarea rows={3} value={f.offering} onChange={(e) => setF({ ...f, offering: e.target.value })} /></label>
      <div className="goal-grid">
        {GOALS.map((g) => <button type="button" key={g.key} className={`goal-chip${goals.includes(g.key) ? " on" : ""}`} onClick={() => setGoals(goals.includes(g.key) ? goals.filter((x) => x !== g.key) : [...goals, g.key])}>{g.label}</button>)}
      </div>
      {m.el}
      <div className="modal-actions"><button type="submit">Save</button></div>
    </form>
  );
}

function BrandTab() {
  const ws = useWs();
  const [b, setB] = useState<Rec>({ tone: "", description: "", logo_url: "", primary_color: "" });
  const m = useMsg();
  useEffect(() => { if (ws) wsApi.get(ws, "settings").then((r) => setB((x) => ({ ...x, ...r.brand }))); }, [ws]);
  const save = async (e: FormEvent) => { e.preventDefault(); try { await wsApi.put(ws, "settings/brand", b); m.ok("Saved."); } catch (x) { m.fail(x); } };
  return (
    <form className="admin-form" onSubmit={save}>
      <p className="muted small">The AI uses your tone and notes when writing for you.</p>
      <label>Tone of voice<input value={b.tone} onChange={(e) => setB({ ...b, tone: e.target.value })} placeholder="e.g. warm, direct, no jargon" /></label>
      <label>Brand notes<textarea rows={3} value={b.description} onChange={(e) => setB({ ...b, description: e.target.value })} /></label>
      <label>Logo URL<input value={b.logo_url} onChange={(e) => setB({ ...b, logo_url: e.target.value })} /></label>
      <label>Primary color (#rrggbb)<input value={b.primary_color} onChange={(e) => setB({ ...b, primary_color: e.target.value })} /></label>
      {m.el}
      <div className="modal-actions"><button type="submit">Save</button></div>
    </form>
  );
}

function AiTab() {
  const ws = useWs();
  const [info, setInfo] = useState<Rec | null>(null);
  const [provider, setProvider] = useState("anthropic");
  const [key, setKey] = useState("");
  const [model, setModel] = useState("");
  const [tick, setTick] = useState(0);
  const m = useMsg();
  useEffect(() => { if (ws) wsApi.get(ws, "ai/keys").then(setInfo).catch(m.fail); }, [ws, tick]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async (e: FormEvent) => { e.preventDefault(); try { await wsApi.put(ws, `ai/keys/${provider}`, { key, model: model || undefined }); setKey(""); setModel(""); setTick((t) => t + 1); m.ok("Key saved (encrypted)."); } catch (x) { m.fail(x); } };
  return (
    <div className="admin-form">
      <p className="muted small">Bring your own key. It's encrypted at rest and never shown again — only the last 4 characters. AI usage is billed by your provider, to you.</p>
      {info && !info.encryption_configured && <Notice>Key storage isn't configured on this server yet, so keys can't be saved.</Notice>}
      {info?.keys.map((k: Rec) => (
        <div key={k.provider} className="admin-inline-form">
          <span><strong>{k.provider}</strong> …{k.key_last4} · {k.model}</span>
          <button className="ghost" onClick={async () => { await wsApi.del(ws, `ai/keys/${k.provider}`); setTick((t) => t + 1); }}>Remove</button>
        </div>
      ))}
      <form onSubmit={save} className="admin-inline-form">
        <select value={provider} onChange={(e) => setProvider(e.target.value)}>{info?.providers.map((p: string) => <option key={p}>{p}</option>)}</select>
        <input type="password" placeholder="API key" value={key} onChange={(e) => setKey(e.target.value)} required autoComplete="off" />
        <input placeholder={`Model (default ${info?.defaults?.[provider] ?? ""})`} value={model} onChange={(e) => setModel(e.target.value)} />
        <button type="submit">Save key</button>
      </form>
      {m.el}
    </div>
  );
}

function NotificationsTab() {
  const ws = useWs();
  const [n, setN] = useState<Rec>({});
  const m = useMsg();
  const keys = ["task_reminders", "weekly_digest", "outreach_replies", "product_updates"];
  useEffect(() => { if (ws) wsApi.get(ws, "settings").then((r) => setN(r.notifications)); }, [ws]);
  const toggle = async (k: string, v: boolean) => { setN({ ...n, [k]: v }); try { await wsApi.put(ws, "settings/notifications", { [k]: v }); m.ok("Saved."); } catch (x) { m.fail(x); } };
  return (
    <div className="admin-form">
      <Notice>Preferences are saved, but no notification emails are sent until an email provider is configured.</Notice>
      {keys.map((k) => <label key={k} className="check-row"><input type="checkbox" checked={!!n[k]} onChange={(e) => toggle(k, e.target.checked)} /> {k.replace(/_/g, " ")}</label>)}
      {m.el}
    </div>
  );
}

function TeamTab() {
  const ws = useWs();
  const { user } = useAuth();
  const [members, setMembers] = useState<Rec[]>([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("member");
  const [tick, setTick] = useState(0);
  const m = useMsg();
  useEffect(() => { if (ws) wsApi.get<{ members: Rec[] }>(ws, "settings/team").then((r) => setMembers(r.members)); }, [ws, tick]);
  const add = async (e: FormEvent) => { e.preventDefault(); try { await wsApi.post(ws, "settings/team", { email, role }); setEmail(""); setTick((t) => t + 1); m.ok("Added."); } catch (x) { m.fail(x); } };
  return (
    <div>
      <table className="data-table static">
        <thead><tr><th>Name</th><th>Email</th><th>Role</th><th /></tr></thead>
        <tbody>
          {members.map((x) => (
            <tr key={x.id}>
              <td>{x.name}</td><td>{x.email}</td><td>{x.role}</td>
              <td>{x.role !== "owner" && <button className="ghost" onClick={async () => { try { await wsApi.del(ws, `settings/team/${x.id}`); setTick((t) => t + 1); } catch (e) { m.fail(e); } }}>{x.id === user?.id ? "Leave" : "Remove"}</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <form onSubmit={add} className="admin-inline-form" style={{ marginTop: 16 }}>
        <input type="email" placeholder="Email of an existing account" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <select value={role} onChange={(e) => setRole(e.target.value)}><option>member</option><option>admin</option></select>
        <button type="submit">Add member</button>
      </form>
      <p className="muted small">Invitation emails aren't available yet — the person must already have an account.</p>
      {m.el}
    </div>
  );
}

function BillingTab() {
  const ws = useWs();
  const [u, setU] = useState<Rec | null>(null);
  const [b, setB] = useState<Rec | null>(null);
  const m = useMsg();
  useEffect(() => {
    if (!ws) return;
    wsApi.get(ws, "settings/usage").then(setU).catch(m.fail);
    wsApi.get(ws, "billing/status").then(setB).catch(() => {});
  }, [ws]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!u) return <p className="muted">Loading…</p>;
  const s = u.subscription;
  return (
    <div>
      <div className="admin-form">
        <p><strong>{s.plan_name ?? "No plan"}</strong> — status: {s.status}{s.price_display ? ` · ${s.price_display}` : ""}{s.current_period_end ? ` · renews/ends ${new Date(s.current_period_end).toLocaleDateString()}` : ""}</p>
        {b?.subscription?.provider === "razorpay" && b.subscription.status === "active" && (
          <button className="ghost" onClick={async () => { if (confirm("Cancel at the end of the billing cycle?")) { try { const r = await wsApi.post(ws, "billing/cancel"); m.ok(r.note); } catch (e) { m.fail(e); } } }}>Cancel subscription</button>
        )}
        {m.el}
      </div>
      <h2 className="admin-h2">Usage</h2>
      {u.usage.length === 0 ? <p className="muted small">No usage metrics are configured.</p> : (
        <table className="data-table static">
          <thead><tr><th>Metric</th><th>Used</th><th>Limit</th></tr></thead>
          <tbody>{u.usage.map((x: Rec) => <tr key={x.key}><td>{x.title}</td><td>{x.used}{x.unit ? ` ${x.unit}` : ""}</td><td>{!x.granted ? "not included" : x.limit === null ? "unlimited" : x.limit}</td></tr>)}</tbody>
        </table>
      )}
      <h2 className="admin-h2">Features</h2>
      {u.features.length === 0 ? <p className="muted small">No features are configured.</p> : <ul className="plan-list">{u.features.map((f: Rec) => <li key={f.key} style={{ opacity: f.enabled ? 1 : 0.5 }}>{f.title}{f.enabled ? "" : " (not included)"}</li>)}</ul>}
    </div>
  );
}
