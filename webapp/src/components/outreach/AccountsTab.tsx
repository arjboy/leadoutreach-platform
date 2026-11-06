"use client";
import { useCallback, useEffect, useState } from "react";
import { Empty, Modal, Pill, Skeleton, useToast } from "../ui";
import { api, sb } from "@/lib/supabase";

interface Acct { id: number; channel: "email" | "whatsapp"; label: string; address: string; config: Record<string, unknown>; daily_cap: number; is_default: boolean; status: string }
const ROLE: Record<string, string> = { ready: "success", needs_reauth: "danger", manual: "info" };
const PRESETS: Record<string, { host: string; port: number; secure: boolean; note: string }> = {
  gmail: { host: "smtp.gmail.com", port: 465, secure: true, note: "Use a Google App Password (Google Account → Security → 2-Step Verification → App passwords)." },
  outlook: { host: "smtp.office365.com", port: 587, secure: false, note: "Use your Microsoft 365 / Outlook account; app passwords may be required." },
  zoho: { host: "smtp.zoho.com", port: 465, secure: true, note: "Use a Zoho app-specific password." },
  custom: { host: "", port: 587, secure: false, note: "Any SMTP server (your host, Brevo, SendGrid, Mailgun…)." },
};

export default function AccountsTab() {
  const toast = useToast();
  const [rows, setRows] = useState<Acct[] | null>(null);
  const [smtp, setSmtp] = useState<Record<string, string | number | boolean> | null>(null);
  const [wa, setWa] = useState<Record<string, string> | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => { const { data } = await sb().from("lo_accounts").select("id,channel,label,address,config,daily_cap,is_default,status").order("id"); setRows((data as Acct[]) || []); }, []);
  useEffect(() => { load(); }, [load]);

  async function call(body: Record<string, unknown>, ok: string) {
    setBusy(true);
    try { await api("/api/accounts", body); toast(ok, "ok"); await load(); return true; }
    catch (e) { toast(e instanceof Error ? e.message : "Failed", "err"); await load(); return false; }
    finally { setBusy(false); }
  }
  const email = (rows || []).filter((r) => r.channel === "email"), whats = (rows || []).filter((r) => r.channel === "whatsapp");

  const Row = (a: Acct) => (
    <div key={a.id} className="card row"><div style={{ flex: 1, minWidth: 180 }}><b>{a.label}</b> {a.is_default && <Pill role="accent">default</Pill>}<div className="muted small">{a.address || (a.channel === "whatsapp" && !(a.config as { engine_url?: string }).engine_url ? "Click-to-chat (manual send)" : "")}</div></div>
      <Pill role={ROLE[a.status] || "neutral"}>{a.status.replace("_", " ")}</Pill><span className="muted small">cap {a.daily_cap}/day</span>
      {a.channel === "email" && <button className="btn sm" disabled={busy} onClick={() => call({ action: "test_smtp", id: a.id }, "Connection works")}>Test</button>}
      {!a.is_default && <button className="btn sm" onClick={() => call({ action: "set_default", id: a.id, channel: a.channel }, "Default updated")}>Make default</button>}
      <button className="btn sm ghost" onClick={async () => { if (confirm(`Remove ${a.label}? Its saved credentials are deleted.`)) { await sb().from("lo_accounts").delete().eq("id", a.id); load(); } }}>Remove</button></div>);

  return (
    <div className="col" style={{ gap: 20 }}>
      {rows === null ? <Skeleton rows={3} /> : <>
        <section className="col"><div className="row"><h3 style={{ flex: 1 }}>Email accounts</h3><button className="btn primary" onClick={() => setSmtp({ preset: "gmail", ...PRESETS.gmail, label: "", user: "", from: "", pass: "", daily_cap: 40 })}>Add email account</button></div>
          {email.length === 0 ? <div className="card"><Empty title="No email account" hint="Connect any SMTP account (Gmail with an app password works). Passwords are encrypted before they are stored and never shown again." /></div> : email.map(Row)}</section>
        <section className="col"><div className="row"><h3 style={{ flex: 1 }}>WhatsApp</h3><button className="btn primary" onClick={() => setWa({ label: "", url: "", token: "", number: "", daily_cap: "30" })}>Add WhatsApp account</button></div>
          <div className="banner info small"><div>Automating WhatsApp through an unofficial connection can get a number restricted. Keep volume low. Without an engine, messages open in WhatsApp and you press Send yourself (safest).</div></div>
          {whats.length === 0 ? <div className="card"><Empty title="No WhatsApp account" hint="Add a click-to-chat account (no setup), or connect your own WhatsApp engine service." /></div> : whats.map(Row)}</section></>}

      {smtp && <Modal title="Add email account" onClose={() => setSmtp(null)} actions={<><button className="btn" onClick={() => setSmtp(null)}>Cancel</button><button className="btn primary" disabled={busy || !smtp.host || !smtp.user || !smtp.pass} onClick={async () => { if (await call({ action: "save_smtp", ...smtp }, "Account saved")) setSmtp(null); }}>{busy ? "Saving…" : "Save account"}</button></>}>
        <label className="field">Provider<select value={String(smtp.preset)} onChange={(e) => setSmtp({ ...smtp, preset: e.target.value, ...PRESETS[e.target.value] })}><option value="gmail">Gmail</option><option value="outlook">Outlook / Microsoft 365</option><option value="zoho">Zoho</option><option value="custom">Other SMTP</option></select></label>
        <div className="muted small">{PRESETS[String(smtp.preset)].note}</div>
        <div className="grid g2"><label className="field">Label<input className="input" value={String(smtp.label)} onChange={(e) => setSmtp({ ...smtp, label: e.target.value })} placeholder="Work Gmail" /></label>
          <label className="field">Daily cap<input className="input" type="number" value={Number(smtp.daily_cap)} onChange={(e) => setSmtp({ ...smtp, daily_cap: e.target.value })} /></label>
          <label className="field">SMTP host<input className="input" value={String(smtp.host)} onChange={(e) => setSmtp({ ...smtp, host: e.target.value })} /></label>
          <label className="field">Port<input className="input" type="number" value={Number(smtp.port)} onChange={(e) => setSmtp({ ...smtp, port: e.target.value, secure: Number(e.target.value) === 465 })} /></label>
          <label className="field">Username<input className="input" value={String(smtp.user)} onChange={(e) => setSmtp({ ...smtp, user: e.target.value, from: smtp.from || e.target.value })} autoComplete="off" /></label>
          <label className="field">App password<input className="input" type="password" value={String(smtp.pass)} onChange={(e) => setSmtp({ ...smtp, pass: e.target.value })} autoComplete="new-password" /></label></div>
        <label className="field">From address<input className="input" value={String(smtp.from)} onChange={(e) => setSmtp({ ...smtp, from: e.target.value })} /></label>
      </Modal>}

      {wa && <Modal title="Add WhatsApp account" onClose={() => setWa(null)} actions={<><button className="btn" onClick={() => setWa(null)}>Cancel</button><button className="btn primary" disabled={busy} onClick={async () => { if (await call({ action: "save_wa_engine", ...wa }, "Account saved")) setWa(null); }}>Save</button></>}>
        <label className="field">Label<input className="input" value={wa.label} onChange={(e) => setWa({ ...wa, label: e.target.value })} placeholder="My WhatsApp" /></label>
        <label className="field">Number (optional)<input className="input" value={wa.number} onChange={(e) => setWa({ ...wa, number: e.target.value })} /></label>
        <label className="field">Engine URL (optional — leave empty for click-to-chat)<input className="input" value={wa.url} onChange={(e) => setWa({ ...wa, url: e.target.value })} placeholder="https://wa-engine.example.com" /></label>
        <label className="field">Engine token<input className="input" type="password" value={wa.token} onChange={(e) => setWa({ ...wa, token: e.target.value })} autoComplete="new-password" /></label>
        <label className="field">Daily cap<input className="input" type="number" value={wa.daily_cap} onChange={(e) => setWa({ ...wa, daily_cap: e.target.value })} /></label>
        <div className="muted small">An engine must expose <span className="mono">POST /send</span> with <span className="mono">{`{ to, text }`}</span> and reply <span className="mono">{`{ ok: true }`}</span> (or <span className="mono">{`{ ok:false, error:"not_on_whatsapp" | "logged_out" }`}</span>), authenticated by <span className="mono">Authorization: Bearer &lt;token&gt;</span>. The desktop app's Baileys sidecar can be hosted this way.</div>
      </Modal>}
    </div>
  );
}
