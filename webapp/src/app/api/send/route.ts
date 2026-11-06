import nodemailer from "nodemailer";
import { randomUUID } from "node:crypto";
import { handle, decrypt, getSettings, HttpError, type Ctx } from "@/lib/server";
import { judge, limitsFor, pickAccount, targetOf, type Account, type Lead, type QItem } from "@/lib/outreach-server";

export const runtime = "nodejs";
export const maxDuration = 60;

const UNSUB = "\n\n—\nIf you'd rather not hear from me, just reply STOP and I won't contact you again.";
const esc = (s: string) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]!));

async function record(ctx: Ctx, item: QItem, lead: Lead, account: Account, ok: boolean, error = "") {
  const now = new Date().toISOString();
  if (ok) {
    await ctx.sb.from("lo_queue").update({ status: "sent", sent_at: now, error: "" }).eq("id", item.id);
    await ctx.sb.from("lo_history").insert({ user_id: ctx.userId, lead_id: lead.id, queue_id: item.id, channel: item.channel, account_id: account.id, target: targetOf(lead, item.channel), outcome: "sent" });
    await ctx.sb.from("lo_leads").update({ status: "sent", pipeline: lead.pipeline === "New" ? "Contacted" : lead.pipeline, last_contacted: now, updated_at: now }).eq("id", lead.id);
    await ctx.sb.from("lo_activity").insert({ user_id: ctx.userId, lead_id: lead.id, kind: item.channel, detail: `Sent via ${account.label}${item.subject ? `: ${item.subject}` : ""}` });
  } else {
    await ctx.sb.from("lo_queue").update({ status: "failed", error }).eq("id", item.id);
    await ctx.sb.from("lo_activity").insert({ user_id: ctx.userId, lead_id: lead.id, kind: "send_failed", detail: `${item.channel}: ${error}` });
  }
}

/**
 * Sends ONE queue item. The browser runs the loop (delays, pause/stop) and calls this per item, so no request is long-lived.
 * Order matters for "never double-send": checks -> atomically claim (pending -> sending, with an attempt id) -> send -> record.
 * If this request dies after the claim, the item stays 'sending' and the UI turns it into 'needs_review' — it is never auto-retried.
 */
export const POST = handle(async (req, ctx) => {
  const { queueId, dayStart, hour, manual } = await req.json();
  const { data: row } = await ctx.sb.from("lo_queue").select("*, lo_leads(id,name,phone_norm,email,city,niche,pipeline)").eq("id", queueId).single();
  if (!row) throw new HttpError(404, "Queue item not found");
  const item = row as QItem & { lo_leads: Lead };
  const lead = item.lo_leads;
  const account = await pickAccount(ctx, item.channel, item.account_id);
  if (!account) return { status: "stop", reason: "no_account" };
  const s = await getSettings(ctx);
  const limits = limitsFor(s, item.channel);

  // Manual WhatsApp (click-to-chat): the user already pressed Send in WhatsApp; we only record it, with the same rules.
  if (manual && item.channel === "whatsapp") {
    if (item.status !== "pending") return { status: "skipped", reason: "not_pending" };
    const v = await judge(ctx, item, lead, limits, account, { dayStart, hour }, { checkCap: false });
    if (!v.ok && v.kind === "skip") { await ctx.sb.from("lo_queue").update({ status: "skipped", error: v.reason }).eq("id", item.id).eq("status", "pending"); return { status: "skipped", reason: v.reason }; }
    const { data: claimed } = await ctx.sb.from("lo_queue").update({ status: "sending", attempt_id: randomUUID(), claimed_at: new Date().toISOString() }).eq("id", item.id).eq("status", "pending").select("id");
    if (!claimed?.length) return { status: "skipped", reason: "already_claimed" };
    await record(ctx, item, lead, account, true);
    return { status: "sent" };
  }

  if (item.status !== "pending") return { status: "skipped", reason: "not_pending" };
  if (account.status === "needs_reauth") return { status: "stop", reason: "needs_reauth" };

  const v = await judge(ctx, item, lead, limits, account, { dayStart, hour });
  if (!v.ok) {
    if (v.kind === "skip") { await ctx.sb.from("lo_queue").update({ status: "skipped", error: v.reason }).eq("id", item.id).eq("status", "pending"); return { status: "skipped", reason: v.reason }; }
    return { status: v.kind, reason: v.reason };   // wait (quiet hours) / stop (cap reached): item stays pending
  }

  const { data: claimed } = await ctx.sb.from("lo_queue").update({ status: "sending", attempt_id: randomUUID(), claimed_at: new Date().toISOString() }).eq("id", item.id).eq("status", "pending").select("id");
  if (!claimed?.length) return { status: "skipped", reason: "already_claimed" };

  try {
    if (item.channel === "email") {
      const cfg = account.config as { host: string; port: number; secure: boolean; user: string; from: string };
      const t = nodemailer.createTransport({ host: cfg.host, port: cfg.port, secure: cfg.secure, auth: { user: cfg.user, pass: decrypt(account.secret) }, connectionTimeout: 15000, greetingTimeout: 15000, socketTimeout: 25000 });
      const text = item.body + UNSUB;
      const info = await t.sendMail({ from: cfg.from || cfg.user, to: lead.email.trim(), subject: item.subject || "(no subject)", text, html: `<div style="white-space:pre-wrap;font-family:system-ui,sans-serif">${esc(text)}</div>` });
      if (!info.accepted?.length) throw Object.assign(new Error("Provider did not accept the message"), { code: "rejected" });
    } else {
      const url = (account.config as { engine_url?: string }).engine_url;
      if (!url) throw Object.assign(new Error("No WhatsApp engine configured"), { code: "manual_only" });
      const r = await fetch(`${url.replace(/\/$/, "")}/send`, { method: "POST", signal: AbortSignal.timeout(45000),
        headers: { "content-type": "application/json", ...(account.secret ? { authorization: `Bearer ${decrypt(account.secret)}` } : {}) }, body: JSON.stringify({ to: lead.phone_norm, text: item.body }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok || j.ok === false) {
        if (r.status === 503 || j.error === "logged_out" || j.error === "not_connected") {
          await ctx.sb.from("lo_queue").update({ status: "pending", attempt_id: null }).eq("id", item.id);   // nothing went out: safe to retry later
          await ctx.sb.from("lo_accounts").update({ status: "needs_reauth" }).eq("id", account.id);
          return { status: "stop", reason: "logged_out" };
        }
        throw Object.assign(new Error(j.error || `Engine error ${r.status}`), { code: j.error });
      }
    }
    await record(ctx, item, lead, account, true);
    return { status: "sent" };
  } catch (e) {
    const err = e as Error & { code?: string; responseCode?: number };
    const raw = err.code || "";
    const auth = /EAUTH|535|534|Invalid login/i.test(`${raw} ${err.message}`);
    const code = auth ? "auth_failed" : /invalid.*(address|recipient)|550|553|5\.1\.1/i.test(err.message) ? "invalid_email" : raw === "not_on_whatsapp" ? "not_on_whatsapp" : (raw || err.message).slice(0, 160);
    if (auth) await ctx.sb.from("lo_accounts").update({ status: "needs_reauth" }).eq("id", account.id);
    await record(ctx, item, lead, account, false, code);
    return { status: "failed", error: code, fatal: !["invalid_email", "invalid_number", "not_on_whatsapp"].includes(code) };
  }
});
