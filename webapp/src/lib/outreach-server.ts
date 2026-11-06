// Shared outreach rules (server side). Ports the safety rules of leadgen/services/outreach.py + preflight.py:
// suppression check before every send, global contact-history window, per-account daily cap + warm-up, quiet hours.
import type { Ctx } from "./server";
import { capForDay, inQuietHours, limitsFromSettings, type Limits } from "./limits";

export interface QItem { id: number; lead_id: number; channel: "email" | "whatsapp"; account_id: number | null; subject: string; body: string; status: string }
export interface Lead { id: number; name: string; phone_norm: string; email: string; city: string; niche: string; pipeline: string }
export interface Account { id: number; channel: string; label: string; address: string; config: Record<string, unknown>; secret: string; daily_cap: number; is_default: boolean; status: string }
export interface TimeCtx { dayStart: string; hour: number }

export type Verdict =
  | { ok: true }
  | { ok: false; kind: "skip"; reason: "suppressed" | "invalid_number" | "invalid_email" | "recent_contact" }
  | { ok: false; kind: "wait"; reason: "quiet_hours" }
  | { ok: false; kind: "stop"; reason: "cap_reached" };

export const limitsFor = (s: Record<string, string>, ch: "email" | "whatsapp"): Limits => limitsFromSettings(s, ch);
export const targetOf = (l: Lead, ch: string) => (ch === "email" ? l.email.trim().toLowerCase() : l.phone_norm);

export async function pickAccount(ctx: Ctx, channel: string, id: number | null): Promise<Account | null> {
  let q = ctx.sb.from("lo_accounts").select("*").eq("channel", channel);
  q = id ? q.eq("id", id) : q.order("is_default", { ascending: false }).order("id").limit(1);
  const { data } = await q;
  return ((data || [])[0] as Account) || null;
}

export async function sentToday(ctx: Ctx, channel: string, accountId: number, dayStart: string): Promise<number> {
  const { count } = await ctx.sb.from("lo_history").select("id", { count: "exact", head: true })
    .eq("channel", channel).eq("account_id", accountId).eq("outcome", "sent").gte("ts", dayStart);
  return count || 0;
}

async function dayIndex(ctx: Ctx, channel: string, accountId: number): Promise<number> {
  const since = new Date(Date.now() - 90 * 864e5).toISOString();
  const { data } = await ctx.sb.from("lo_history").select("ts").eq("channel", channel).eq("account_id", accountId).eq("outcome", "sent").gte("ts", since).limit(5000);
  return new Set((data || []).map((r: { ts: string }) => r.ts.slice(0, 10))).size + 1;
}

export async function capRemaining(ctx: Ctx, limits: Limits, account: Account, dayStart: string): Promise<number> {
  const idx = limits.warmup ? await dayIndex(ctx, account.channel, account.id) : 1;
  const cap = Math.min(account.daily_cap, capForDay(limits, idx));
  return Math.max(0, cap - (await sentToday(ctx, account.channel, account.id, dayStart)));
}

export async function suppressed(ctx: Ctx, lead: Lead): Promise<boolean> {
  const ors = [lead.phone_norm && `phone_norm.eq.${lead.phone_norm}`, lead.email && `email.eq.${lead.email.trim().toLowerCase()}`].filter(Boolean) as string[];
  if (!ors.length) return false;
  const { count } = await ctx.sb.from("lo_suppression").select("id", { count: "exact", head: true }).or(ors.join(","));
  return (count || 0) > 0;
}

export async function recentlyContacted(ctx: Ctx, target: string, windowDays: number, exceptQueueId?: number): Promise<boolean> {
  if (!target || windowDays <= 0) return false;
  const since = new Date(Date.now() - windowDays * 864e5).toISOString();
  let q = ctx.sb.from("lo_history").select("id", { count: "exact", head: true }).eq("target", target).eq("outcome", "sent").gte("ts", since);
  if (exceptQueueId) q = q.neq("queue_id", exceptQueueId);
  const { count } = await q;
  return (count || 0) > 0;
}

export async function judge(ctx: Ctx, item: QItem, lead: Lead, limits: Limits, account: Account, t: TimeCtx, opts: { checkCap?: boolean } = {}): Promise<Verdict> {
  const target = targetOf(lead, item.channel);
  if (!target) return { ok: false, kind: "skip", reason: item.channel === "email" ? "invalid_email" : "invalid_number" };
  if (await suppressed(ctx, lead)) return { ok: false, kind: "skip", reason: "suppressed" };
  if (await recentlyContacted(ctx, target, limits.history_window_days, item.id)) return { ok: false, kind: "skip", reason: "recent_contact" };
  if (inQuietHours(limits, t.hour)) return { ok: false, kind: "wait", reason: "quiet_hours" };
  if (opts.checkCap !== false && (await capRemaining(ctx, limits, account, t.dayStart)) <= 0) return { ok: false, kind: "stop", reason: "cap_reached" };
  return { ok: true };
}
