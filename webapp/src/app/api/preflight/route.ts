import { handle, getSettings, HttpError } from "@/lib/server";
import { capRemaining, judge, limitsFor, pickAccount, type Lead, type QItem } from "@/lib/outreach-server";

export const runtime = "nodejs";

/** Pre-flight check shown before every run (port of services/preflight.py): account, N, caps, duration, first 3 messages, skip counts. */
export const POST = handle(async (req, ctx) => {
  const { channel, n = 10, accountId = null, dayStart, hour } = await req.json();
  if (!["email", "whatsapp"].includes(channel)) throw new HttpError(400, "Bad channel");
  const s = await getSettings(ctx);
  const limits = limitsFor(s, channel);
  const account = await pickAccount(ctx, channel, accountId);
  if (!account) return { ok: false, blocker: channel === "email" ? "Add an email account in Outreach → Accounts first." : "Add a WhatsApp account in Outreach → Accounts first." };
  if (account.status === "needs_reauth") return { ok: false, blocker: `${account.label} needs re-authentication. Open Accounts and run the connection test.` };

  const { data: items } = await ctx.sb.from("lo_queue").select("*, lo_leads(id,name,phone_norm,email,city,niche,pipeline)")
    .eq("channel", channel).eq("status", "pending").lte("scheduled_at", new Date().toISOString()).order("id").limit(Math.max(n * 3, 50));
  const remaining = await capRemaining(ctx, limits, account, dayStart);
  const skips: Record<string, number> = { suppressed: 0, invalid_number: 0, invalid_email: 0, recent_contact: 0 };
  const eligible: { item: QItem; lead: Lead }[] = [];
  for (const row of (items || []) as (QItem & { lo_leads: Lead })[]) {
    const v = await judge(ctx, row, row.lo_leads, limits, account, { dayStart, hour }, { checkCap: false });
    if (v.ok) eligible.push({ item: row, lead: row.lo_leads });
    else if (v.kind === "skip") skips[v.reason]++;
    if (eligible.length >= n) break;
  }
  const willSend = Math.min(eligible.length, remaining);
  const avg = (limits.min_delay_s + limits.max_delay_s) / 2;
  return {
    ok: true, account: { id: account.id, label: account.label, address: account.address, status: account.status }, channel,
    requested: n, eligible: eligible.length, will_send: willSend, cap_remaining: remaining, daily_cap: Math.min(account.daily_cap, limits.daily_cap), skips,
    est_seconds: Math.round(Math.max(0, willSend - 1) * avg), delay: [limits.min_delay_s, limits.max_delay_s], samples: eligible.slice(0, 3).map((e) => ({ to: e.lead.name, subject: e.item.subject, body: e.item.body })),
    quiet_hours: limits.quiet_start !== limits.quiet_end ? [limits.quiet_start, limits.quiet_end] : null,
    mode: channel === "whatsapp" && !(account.config as { engine_url?: string }).engine_url ? "manual" : "auto",
  };
});
