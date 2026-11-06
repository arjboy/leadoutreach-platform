"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { useApp } from "../session";
import { Empty, Modal, Pill, QUEUE_ROLE, Skeleton, fmtDate, useToast } from "../ui";
import { api, sb } from "@/lib/supabase";
import { limitsFromSettings } from "@/lib/limits";
import { waLink } from "@/lib/phone";

interface Row { id: number; channel: "email" | "whatsapp"; status: string; error: string; subject: string; body: string; scheduled_at: string; sent_at: string | null; claimed_at: string | null; lo_leads: { id: number; name: string; phone_norm: string; email: string } }
interface Pre { ok: boolean; blocker?: string; account?: { label: string; address: string }; will_send: number; eligible: number; cap_remaining: number; daily_cap: number; est_seconds: number; skips: Record<string, number>; samples: { to: string; subject: string; body: string }[]; delay: number[]; quiet_hours: number[] | null; mode: "auto" | "manual" }
const SKIP_LABEL: Record<string, string> = { suppressed: "on the do-not-contact list", invalid_number: "no valid phone number", invalid_email: "no email address", recent_contact: "contacted recently" };
interface RunState { state: "running" | "paused" | "done"; sent: number; failed: number; skipped: number; wait: number; reason: string; target: number }
const day = () => { const d = new Date(); const h = d.getHours(); d.setHours(0, 0, 0, 0); return { dayStart: d.toISOString(), hour: h }; };
const fmtDur = (s: number) => (s < 90 ? `${s}s` : `${Math.round(s / 60)} min`);

export default function QueueTab() {
  const { settings } = useApp();
  const toast = useToast();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [filter, setFilter] = useState("pending");
  const [channel, setChannel] = useState<"whatsapp" | "email">("whatsapp");
  const [n, setN] = useState(10);
  const [pre, setPre] = useState<Pre | null>(null);
  const [run, setRun] = useState<RunState | null>(null);
  const ctl = useRef({ stop: false });
  const [manual, setManual] = useState<Row | null>(null);

  const load = useCallback(async () => {
    // Crash recovery: anything stuck in 'sending' (claimed > 3 min ago, no live runner) becomes needs_review and is NEVER auto-retried.
    {
      const cutoff = new Date(Date.now() - 3 * 60000).toISOString();
      await sb().from("lo_queue").update({ status: "needs_review", error: "Interrupted while sending — check the channel before retrying" }).eq("status", "sending").lt("claimed_at", cutoff);
    }
    const { data } = await sb().from("lo_queue").select("*, lo_leads(id,name,phone_norm,email)").order("id", { ascending: false }).limit(300);
    setRows((data as Row[]) || []);
  }, []);
  useEffect(() => { load(); }, [load]);

  const counts = (rows || []).reduce<Record<string, number>>((a, r) => ((a[r.status] = (a[r.status] || 0) + 1), a), {});
  const shown = (rows || []).filter((r) => (filter === "all" ? true : r.status === filter));
  const limits = limitsFromSettings(settings, channel);

  async function preflight() {
    try { const p = await api<Pre>("/api/preflight", { channel, n, ...day() }); setPre(p); if (!p.ok) toast(p.blocker || "Cannot start", "err"); }
    catch (e) { toast(e instanceof Error ? e.message : "Pre-flight failed", "err"); }
  }

  async function start() {
    if (!pre) return;
    setPre(null);
    if (pre.mode === "manual") { const next = (rows || []).filter((r) => r.channel === "whatsapp" && r.status === "pending").slice(-1)[0]; if (next) setManual(next); else toast("Nothing pending", ""); return; }
    ctl.current.stop = false;
    const st: RunState = { state: "running", sent: 0, failed: 0, skipped: 0, wait: 0, reason: "", target: pre.will_send };
    setRun(st);
    let consecutive = 0;
    const patch = (p: Partial<RunState>) => { Object.assign(st, p); setRun({ ...st }); };
    const { data: pend } = await sb().from("lo_queue").select("id").eq("channel", channel).eq("status", "pending").lte("scheduled_at", new Date().toISOString()).order("id").limit(Math.max(pre.eligible * 3, 60));
    for (const { id } of (pend || []) as { id: number }[]) {
      if (st.sent >= st.target) break;
      if (ctl.current.stop) { patch({ state: "paused", reason: "Stopped by you." }); await load(); return; }
      let r: { status: string; reason?: string; error?: string; fatal?: boolean };
      try { r = await api("/api/send", { queueId: id, ...day() }); }
      catch (e) { patch({ state: "paused", reason: `Paused: ${e instanceof Error ? e.message : "request failed"}` }); await load(); return; }
      if (r.status === "sent") { consecutive = 0; patch({ sent: st.sent + 1 }); }
      else if (r.status === "skipped") patch({ skipped: st.skipped + 1 });
      else if (r.status === "failed") { patch({ failed: st.failed + 1 }); if (r.fatal) consecutive++; if (consecutive >= limits.stop_after_failures) { patch({ state: "paused", reason: `Paused automatically after ${consecutive} failures in a row (${r.error}). Fix the account, then resume.` }); await load(); return; } }
      else if (r.status === "wait") { patch({ state: "paused", reason: "Paused: quiet hours. Resume after they end." }); await load(); return; }
      else if (r.status === "stop") { const why: Record<string, string> = { cap_reached: "Daily cap reached for this account.", needs_reauth: "The account needs re-authentication (Outreach → Accounts → Test).", logged_out: "The WhatsApp session is logged out. Re-link it, then resume.", no_account: "No account configured." }; patch({ state: "paused", reason: why[r.reason || ""] || "Stopped." }); await load(); return; }
      await load();
      if (r.status === "sent" && st.sent < st.target) {
        const d = Math.round(limits.min_delay_s + Math.random() * (limits.max_delay_s - limits.min_delay_s));
        for (let s = d; s > 0; s--) { if (ctl.current.stop) break; patch({ wait: s }); await new Promise((x) => setTimeout(x, 1000)); }
        patch({ wait: 0 });
      }
    }
    patch({ state: "done", reason: "" }); await load();
  }

  async function act(id: number, a: "retry" | "remove" | "sent") {
    if (a === "remove") await sb().from("lo_queue").delete().eq("id", id);
    else if (a === "retry") await sb().from("lo_queue").update({ status: "pending", error: "", attempt_id: null }).eq("id", id);
    else await api("/api/send", { queueId: id, manual: true, ...day() });
    load();
  }

  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="card col">
        <div className="row"><h3 style={{ flex: 1 }}>Send next N messages</h3>
          <div className="row">{(["whatsapp", "email"] as const).map((c) => <button key={c} className={`btn sm ${channel === c ? "primary" : ""}`} onClick={() => setChannel(c)}>{c === "email" ? "Email" : "WhatsApp"}</button>)}</div>
          <label className="row small muted">How many<input className="input" style={{ width: 80, height: 30 }} type="number" min={1} max={500} value={n} onChange={(e) => setN(Math.max(1, Number(e.target.value) || 1))} /></label>
          <button className="btn primary" disabled={run?.state === "running"} onClick={preflight}>Review &amp; start</button></div>
        <div className="muted small">Every run starts with a pre-flight check. Delays of {limits.min_delay_s}–{limits.max_delay_s}s are enforced between messages, with a daily cap of {limits.daily_cap}. Keep this tab open while a run is in progress.</div>
        {run && <div className={`banner ${run.state === "paused" ? "warn" : run.state === "done" ? "ok" : "info"}`} role="status"><div style={{ flex: 1 }}>
          <b>{run.state === "running" ? "Running" : run.state === "paused" ? "Paused" : "Finished"}</b> — {run.sent}/{run.target} sent · {run.failed} failed · {run.skipped} skipped{run.wait > 0 && ` · next in ${run.wait}s`}{run.reason && <div style={{ marginTop: 4 }}>{run.reason}</div>}</div>
          {run.state === "running" && <button className="btn sm danger" onClick={() => { ctl.current.stop = true; }}>Pause</button>}</div>}
      </div>

      <div className="row">{["pending", "sending", "needs_review", "sent", "failed", "skipped", "all"].map((f) => <button key={f} className={`btn sm ${filter === f ? "primary" : ""}`} onClick={() => setFilter(f)}>{f.replace("_", " ")}{f !== "all" && counts[f] ? ` · ${counts[f]}` : ""}</button>)}</div>
      {rows === null ? <Skeleton /> : shown.length === 0 ? <div className="card"><Empty title="Nothing here" hint={filter === "pending" ? "Select leads on the Leads page and choose “Add to outreach”." : undefined} /></div> : (
        <div className="table-wrap"><table><thead><tr><th>Lead</th><th>Channel</th><th>Message</th><th>Status</th><th>When</th><th /></tr></thead><tbody>
          {shown.map((r) => (
            <tr key={r.id}><td style={{ fontWeight: 600 }}>{r.lo_leads?.name || "—"}</td><td>{r.channel}</td>
              <td className="muted" style={{ maxWidth: 340, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{r.subject ? `${r.subject} — ` : ""}{r.body}</td>
              <td><Pill role={QUEUE_ROLE[r.status]}>{r.status.replace("_", " ")}</Pill>{r.error && <div className="faint small">{r.error}</div>}</td>
              <td className="muted small">{fmtDate(r.sent_at || r.scheduled_at)}</td>
              <td><div className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                {r.status === "needs_review" && <><button className="btn sm" onClick={() => act(r.id, "sent")}>It was sent</button><button className="btn sm" onClick={() => act(r.id, "retry")}>Send again</button></>}
                {r.status === "failed" && <button className="btn sm" onClick={() => act(r.id, "retry")}>Retry</button>}
                {r.status !== "sent" && r.status !== "sending" && <button className="btn sm ghost" onClick={() => act(r.id, "remove")}>Remove</button>}</div></td></tr>))}</tbody></table></div>)}

      {pre?.ok && (
        <Modal title="Pre-flight check" onClose={() => setPre(null)} actions={<><button className="btn" onClick={() => setPre(null)}>Cancel</button><button className="btn primary" disabled={pre.will_send === 0 && pre.mode !== "manual"} onClick={start}>{pre.mode === "manual" ? "Start guided sending" : `Start — send ${pre.will_send}`}</button></>}>
          <div className="grid g2">
            <div><div className="caption">Account</div><b>{pre.account?.label}</b><div className="muted small">{pre.account?.address || (pre.mode === "manual" ? "Click-to-chat (you press Send in WhatsApp)" : "")}</div></div>
            <div><div className="caption">Will send</div><b>{pre.will_send}</b> <span className="muted">of {pre.eligible} eligible · {pre.cap_remaining} left of today's cap ({pre.daily_cap})</span></div>
            <div><div className="caption">Estimated time</div><b>{pre.mode === "manual" ? "You set the pace" : fmtDur(pre.est_seconds)}</b><div className="muted small">{pre.delay[0]}–{pre.delay[1]}s between messages</div></div>
            <div><div className="caption">Quiet hours</div><b>{pre.quiet_hours ? `${pre.quiet_hours[0]}:00–${pre.quiet_hours[1]}:00` : "Off"}</b></div></div>
          {Object.entries(pre.skips).some(([, v]) => v > 0) && <div className="banner warn small"><div>Will be skipped: {Object.entries(pre.skips).filter(([, v]) => v > 0).map(([k, v]) => `${v} ${SKIP_LABEL[k]}`).join(", ")}.</div></div>}
          <div className="caption">First {pre.samples.length} messages</div>
          {pre.samples.map((s, i) => <div key={i} className="card flat"><div className="small muted">To {s.to}</div>{s.subject && <div style={{ fontWeight: 600 }}>{s.subject}</div>}<div style={{ whiteSpace: "pre-wrap" }}>{s.body}</div></div>)}
          {pre.mode === "manual" && <div className="banner info small"><div>No WhatsApp engine is connected, so each message opens in WhatsApp for you to press Send. Add an engine under Accounts to automate this.</div></div>}
        </Modal>)}

      {manual && <ManualSend first={manual} rows={rows || []} onClose={() => { setManual(null); load(); }} />}
    </div>
  );
}

/** Guided click-to-chat: open the chat with the message prefilled, then confirm. Same suppression/history rules apply on confirm. */
function ManualSend({ rows, onClose }: { first: Row; rows: Row[]; onClose: () => void }) {
  const toast = useToast();
  const queue = rows.filter((r) => r.channel === "whatsapp" && r.status === "pending").sort((a, b) => a.id - b.id);
  const [i, setI] = useState(0);
  const cur = queue[i];
  const next = () => setI((x) => x + 1);
  if (!cur) return <Modal title="All done" onClose={onClose} actions={<button className="btn primary" onClick={onClose}>Close</button>}><div className="muted">No more pending WhatsApp messages.</div></Modal>;
  async function confirmSent() {
    try { const r = await api<{ status: string; reason?: string }>("/api/send", { queueId: cur.id, manual: true, ...day() }); if (r.status !== "sent") toast(`Skipped: ${r.reason?.replace("_", " ")}`, ""); next(); }
    catch (e) { toast(e instanceof Error ? e.message : "Failed", "err"); }
  }
  return (
    <Modal title={`Message ${i + 1} of ${queue.length}`} onClose={onClose} actions={<><button className="btn" onClick={next}>Skip</button><button className="btn" onClick={onClose}>Stop</button></>}>
      <div><div className="caption">To</div><b>{cur.lo_leads.name}</b></div>
      <div className="card flat" style={{ whiteSpace: "pre-wrap" }}>{cur.body}</div>
      <div className="row"><a className="btn primary" href={waLink(cur.lo_leads.phone_norm, cur.body)} target="_blank" rel="noreferrer">1. Open in WhatsApp</a><button className="btn" onClick={confirmSent}>2. I sent it</button></div>
    </Modal>
  );
}
