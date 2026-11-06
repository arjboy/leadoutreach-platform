"use client";
import { useEffect, useState } from "react";
import { useApp } from "@/components/session";
import { Pill, useToast } from "@/components/ui";
import { api, sb } from "@/lib/supabase";
import { download } from "@/lib/leads";
import { scoreLead } from "@/lib/scoring";

const COUNTRIES: [string, string][] = [["91", "India (+91)"], ["1", "US / Canada (+1)"], ["44", "United Kingdom (+44)"], ["61", "Australia (+61)"], ["971", "UAE (+971)"], ["65", "Singapore (+65)"], ["49", "Germany (+49)"], ["33", "France (+33)"], ["27", "South Africa (+27)"], ["55", "Brazil (+55)"], ["62", "Indonesia (+62)"], ["92", "Pakistan (+92)"], ["880", "Bangladesh (+880)"], ["234", "Nigeria (+234)"], ["254", "Kenya (+254)"]];

function Limits({ ch, s, set }: { ch: "whatsapp" | "email"; s: Record<string, string>; set: (k: string, v: string) => void }) {
  const d = ch === "email" ? { cap: 40, min: 20, max: 60 } : { cap: 30, min: 45, max: 120 };
  const f = (k: string, label: string, def: number | string, w = 110) => (
    <label className="field" style={{ width: w }}>{label}<input className="input" type="number" value={s[`${ch}_${k}`] ?? ""} placeholder={String(def)} onChange={(e) => set(`${ch}_${k}`, e.target.value)} /></label>);
  return (
    <div className="card col"><h3>{ch === "email" ? "Email" : "WhatsApp"} limits</h3>
      <div className="row">{f("daily_cap", "Daily cap", d.cap)}{f("min_delay_s", "Min delay (s)", d.min)}{f("max_delay_s", "Max delay (s)", d.max)}{f("quiet_start", "Quiet from (hr)", 21)}{f("quiet_end", "Quiet until (hr)", 9)}</div>
      <div className="row">{f("stop_after_failures", "Stop after N failures", 3, 150)}{f("history_window_days", "Don't re-contact within (days)", 30, 210)}
        <label className="row" style={{ gap: 8 }}><input type="checkbox" checked={s[`${ch}_warmup`] === "1"} onChange={(e) => set(`${ch}_warmup`, e.target.checked ? "1" : "0")} />Warm-up ramp</label>
        {s[`${ch}_warmup`] === "1" && <>{f("warmup_start", "Day-1 cap", 5)}{f("warmup_step", "+ per day", 5)}</>}</div>
      <div className="faint small">Set start = end to turn quiet hours off. Quiet hours use your browser's local time.</div></div>);
}

export default function Settings() {
  const { profile, saveProfile, settings, saveSettings, session, projectId } = useApp();
  const toast = useToast();
  const [p, setP] = useState(profile);
  const [s, setS] = useState<Record<string, string>>(settings);
  const [key, setKey] = useState("");
  const [device, setDevice] = useState("");
  const set = (k: string, v: string) => setS((x) => ({ ...x, [k]: v }));
  useEffect(() => { setS(settings); }, [settings]);
  useEffect(() => { setDevice((navigator.userAgent.match(/\((.*?)\)/)?.[1] || "this browser").slice(0, 80)); }, []);

  async function saveAll() {
    try {
      await saveProfile({ display_name: p.display_name, signature: p.signature, country_code: p.country_code, theme: p.theme });
      const keep = Object.fromEntries(Object.entries(s).filter(([k]) => !k.startsWith("places_key")));
      await saveSettings({ ...keep, country_code: p.country_code });
      toast("Settings saved", "ok");
    } catch (e) { toast(e instanceof Error ? e.message : "Could not save", "err"); }
  }
  async function rescore() {
    const thr = Number(s.score_threshold) || 4, minR = Number(s.score_min_reviews) || 0;
    const { data } = await sb().from("lo_leads").select("id,rating,website,reviews,score").limit(20000);
    let n = 0;
    for (const l of (data || []) as { id: number; rating: number | null; website: string; reviews: number | null; score: string }[]) {
      const sc = scoreLead(l.rating, l.website, l.reviews, thr, minR);
      if (sc !== l.score) { await sb().from("lo_leads").update({ score: sc }).eq("id", l.id); n++; }
    }
    toast(`Re-scored: ${n} leads changed`, "ok");
  }
  async function exportAll() {
    const t = ["lo_projects", "lo_leads", "lo_activity", "lo_templates", "lo_suppression", "lo_searches", "lo_campaigns", "lo_queue", "lo_history"];
    const out: Record<string, unknown> = { exported_at: new Date().toISOString(), account: session.user.email, profile };
    for (const n of t) { const { data } = await sb().from(n).select("*").limit(100000); out[n] = data; }
    download("leadoutreach-export.json", "application/json", JSON.stringify(out, null, 2));
  }
  async function eraseAll() {
    if (prompt('This permanently deletes ALL your leads, messages, templates, accounts and settings. Type DELETE to confirm.') !== "DELETE") return;
    for (const n of ["lo_leads", "lo_projects", "lo_templates", "lo_suppression", "lo_searches", "lo_campaigns", "lo_accounts", "lo_queue", "lo_history", "lo_settings"]) await sb().from(n).delete().gte("user_id", "00000000-0000-0000-0000-000000000000");
    toast("All data erased", "ok"); location.reload();
  }
  async function changePassword() {
    const pw = prompt("New password (at least 8 characters):");
    if (!pw) return;
    if (pw.length < 8) { toast("Use at least 8 characters.", "err"); return; }
    const { error } = await sb().auth.updateUser({ password: pw });
    toast(error ? error.message : "Password changed", error ? "err" : "ok");
  }
  async function saveKey() {
    try { await api("/api/accounts", { action: "set_places_key", key }); setKey(""); toast(key ? "Places API key saved (encrypted)" : "Key removed", "ok"); location.reload(); }
    catch (e) { toast(e instanceof Error ? e.message : "Failed", "err"); }
  }

  return (
    <div className="col" style={{ gap: 16, maxWidth: 860 }}>
      <div className="page-head"><div className="grow"><h1>Settings</h1></div><button className="btn primary" onClick={saveAll}>Save changes</button></div>
      <div className="card col"><h3>Profile</h3>
        <div className="grid g2"><label className="field">Your name<input className="input" value={p.display_name} onChange={(e) => setP({ ...p, display_name: e.target.value })} /></label>
          <label className="field">Default phone country<select value={p.country_code} onChange={(e) => setP({ ...p, country_code: e.target.value })}>{COUNTRIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label></div>
        <label className="field">Message signature<textarea value={p.signature} onChange={(e) => setP({ ...p, signature: e.target.value })} /></label>
        <div className="row"><div className="muted small" style={{ flex: 1 }}>Signed in as <b>{session.user.email}</b> · active device: {device}. Signing in elsewhere ends this session.</div><button className="btn sm" onClick={changePassword}>Change password</button></div></div>
      <div className="card col"><h3>Appearance</h3><div className="row">{["system", "dark", "light"].map((m) => <button key={m} className={`btn ${p.theme === m ? "primary" : ""}`} onClick={() => { setP({ ...p, theme: m }); saveProfile({ theme: m }); }}>{m[0].toUpperCase() + m.slice(1)}</button>)}</div></div>
      <div className="card col"><h3>Lead scoring</h3>
        <div className="row"><label className="field" style={{ width: 180 }}>High if rating below<input className="input" type="number" step="0.1" value={s.score_threshold ?? ""} placeholder="4.0" onChange={(e) => set("score_threshold", e.target.value)} /></label>
          <label className="field" style={{ width: 180 }}>Minimum reviews<input className="input" type="number" value={s.score_min_reviews ?? ""} placeholder="0" onChange={(e) => set("score_min_reviews", e.target.value)} /></label>
          <button className="btn" style={{ alignSelf: "flex-end" }} onClick={async () => { await saveSettings({ score_threshold: s.score_threshold ?? "", score_min_reviews: s.score_min_reviews ?? "" }); rescore(); }}>Save &amp; re-score all</button></div>
        <div className="faint small">High = no website and a rating below the threshold (or no rating). Low = rating ≥ 4.5 with a website. A missing rating is never treated as 0.</div></div>
      <Limits ch="whatsapp" s={s} set={set} /><Limits ch="email" s={s} set={set} />
      <div className="card col"><h3>Lead search · Google Places API key {settings.places_key_set ? <Pill role="success">saved</Pill> : <Pill role="warning">not set</Pill>}</h3>
        <div className="row"><input className="input" style={{ maxWidth: 420 }} type="password" autoComplete="new-password" placeholder={settings.places_key_set ? "•••••••• (enter a new key to replace)" : "AIza…"} value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="btn" disabled={!key.trim()} onClick={saveKey}>Save key</button>{settings.places_key_set && <button className="btn ghost" onClick={() => { setKey(""); api("/api/accounts", { action: "set_places_key", key: "" }).then(() => location.reload()); }}>Remove</button>}</div>
        <div className="faint small">Encrypted before storage, used only on the server for your searches, never sent back to your browser. Google bills usage to your own Cloud project.</div></div>
      <div className="card col"><h3>Privacy &amp; data</h3>
        <p className="muted" style={{ margin: 0 }}>Your workspace is private to your account. Data leaves it only when you search or send through your own accounts. There is no analytics or tracking.</p>
        <div className="row"><button className="btn" onClick={exportAll}>Export all my data</button><button className="btn danger" onClick={eraseAll}>Erase all my data</button></div></div>
    </div>
  );
}
