import { providerConfigured } from "./email";
import { materializeExpiry } from "./stats";
import type { Env } from "./types";
import { log, nowSec } from "./util";

/** "Also email customers": service notices to customers who have an e-mail stored on a live licence. */

export const MAX_SEND = 500; // per request: bounded by Worker subrequest limits (one Resend batch call per 50)
const BATCH = 50;
const BATCH_GAP_MS = 600; // Resend allows ~2 requests/second
const ALLOWED_STATUS = ["active", "unused"]; // revoked / expired are never mailed

export interface Recipient {
  email: string;
  name: string | null;
  license_id: string;
}
export interface Filter {
  plan?: string | null;
  statuses?: string[] | null;
}

const csvCell = (v: string) => (/[",\n\r]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v);

export async function selectRecipients(env: Env, f: Filter, now = nowSec()): Promise<Recipient[]> {
  await materializeExpiry(env, now);
  const statuses = (f.statuses?.length ? f.statuses : ALLOWED_STATUS).filter((s) => ALLOWED_STATUS.includes(s));
  if (!statuses.length) return [];
  const where = [`customer_email IS NOT NULL`, `customer_email != ''`, `status IN (${statuses.map(() => "?").join(",")})`];
  const args: unknown[] = [...statuses];
  if (f.plan) {
    where.push("plan = ?");
    args.push(f.plan);
  }
  const rows = (
    await env.DB.prepare(`SELECT id, customer_email, customer_name FROM licenses WHERE ${where.join(" AND ")} ORDER BY created_at, id`).bind(...args).all()
  ).results as { id: string; customer_email: string; customer_name: string | null }[];
  const optout = new Set(((await env.DB.prepare("SELECT email FROM email_optout").all()).results as { email: string }[]).map((r) => r.email));
  const seen = new Map<string, Recipient>();
  for (const r of rows) {
    const email = r.customer_email.trim().toLowerCase();
    if (!email || optout.has(email)) continue;
    const prev = seen.get(email);
    if (!prev) seen.set(email, { email, name: r.customer_name, license_id: r.id });
    else if (!prev.name && r.customer_name) prev.name = r.customer_name;
  }
  return [...seen.values()];
}

export function footer(env: Env): string {
  const product = env.PRODUCT_NAME || "LeadOutreach";
  const contact = env.SUPPORT_EMAIL ? `write to ${env.SUPPORT_EMAIL}` : "reply to this e-mail";
  return `--\nThis is a service notice about your ${product} license or app. It is not marketing. To stop receiving these notices, ${contact} and say "stop notices".`;
}

export function personalize(env: Env, r: Recipient, subject: string, body: string) {
  const greeting = r.name ? `Hi ${r.name.replace(/[\r\n]/g, " ").slice(0, 80)},` : "Hi,";
  return { subject: subject.replace(/[\r\n]/g, " ").slice(0, 200), text: `${greeting}\n\n${body}\n\n${footer(env)}` };
}

/** Everything the dashboard needs when no provider is configured (or as a manual alternative). */
export function fallbackPack(env: Env, rs: Recipient[], subject: string, body: string) {
  return {
    bcc: rs.map((r) => r.email).join(", "),
    csv: "email,name,license_id\n" + rs.map((r) => [r.email, r.name ?? "", r.license_id].map(csvCell).join(",")).join("\n") + "\n",
    subject,
    body: `${body}\n\n${footer(env)}`,
  };
}

export interface SendSummary {
  attempted: number;
  sent: number;
  failed: number;
  errors: string[];
}

/** Resend batch API, one call per BATCH recipients, personalised per recipient, every result logged in email_log. */
export async function sendNotice(
  env: Env,
  rs: Recipient[],
  subject: string,
  body: string,
  fetchImpl: typeof fetch = fetch,
  gapMs = BATCH_GAP_MS,
): Promise<SendSummary> {
  if (!providerConfigured(env)) throw new Error("no provider");
  const out: SendSummary = { attempted: rs.length, sent: 0, failed: 0, errors: [] };
  for (let i = 0; i < rs.length; i += BATCH) {
    const chunk = rs.slice(i, i + BATCH);
    let ok = false;
    let error: string | null = null;
    try {
      const res = await fetchImpl("https://api.resend.com/emails/batch", {
        method: "POST",
        headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, "content-type": "application/json" },
        body: JSON.stringify(
          chunk.map((r) => {
            const p = personalize(env, r, subject, body);
            return { from: env.FROM_EMAIL, to: [r.email], subject: p.subject, text: p.text };
          }),
        ),
      });
      ok = res.ok;
      if (!ok) error = `provider ${res.status}: ${(await res.text().catch(() => "")).slice(0, 160)}`;
    } catch (e) {
      error = String((e as Error)?.message ?? e).slice(0, 200);
    }
    const now = nowSec();
    await env.DB.batch(
      chunk.map((r) =>
        env.DB.prepare("INSERT INTO email_log (ts, license_id, to_email, mode, status, error, subject) VALUES (?1,?2,?3,'resend',?4,?5,?6)").bind(
          now,
          r.license_id,
          r.email,
          ok ? "sent" : "failed",
          ok ? null : error,
          subject.slice(0, 200),
        ),
      ),
    );
    if (ok) out.sent += chunk.length;
    else {
      out.failed += chunk.length;
      if (error && out.errors.length < 3) out.errors.push(error);
      log("warn", "notice batch failed", { err: error });
    }
    if (i + BATCH < rs.length && gapMs > 0) await new Promise((r) => setTimeout(r, gapMs));
  }
  return out;
}
