import type { Env, LicenseRow } from "./types";
import { log, nowSec } from "./util";

export interface Rendered {
  subject: string;
  body: string;
}

const PLAN_TEXT: Record<string, string> = {
  week: "7 days",
  year: "1 year (365 days)",
  lifetime: "lifetime (it never expires)",
};

export function termText(plan: string, termSeconds?: number | null): string {
  if (plan !== "custom") return PLAN_TEXT[plan] ?? plan;
  const s = termSeconds ?? 0;
  const [n, u] = s % 86400 === 0 ? [s / 86400, "day"] : [Math.round(s / 3600), "hour"];
  return `${n} ${u}${n === 1 ? "" : "s"}`;
}

export function providerConfigured(env: Env): boolean {
  return !!(env.RESEND_API_KEY && env.FROM_EMAIL);
}

export function renderKeyEmail(
  env: Env,
  o: { key: string; plan: string; term_seconds?: number | null; redeem_by?: number | null; customer_name?: string | null },
): Rendered {
  const product = env.PRODUCT_NAME || "LeadOutreach";
  const publisher = env.PUBLISHER_NAME || "Arth";
  const term = termText(o.plan, o.term_seconds);
  const greeting = o.customer_name ? `Hi ${o.customer_name.replace(/[\r\n]/g, " ").slice(0, 80)},` : "Hi,";
  const lines = [
    greeting,
    "",
    `Thank you for choosing ${product}. Your license key is:`,
    "",
    `    ${o.key}`,
    "",
    `Plan: ${o.plan === "lifetime" ? "Lifetime" : o.plan === "year" ? "1 year" : o.plan === "custom" ? "Custom" : "1 week"} - valid for ${term}.`,
    "The term starts the first time you activate the key, not when this email is sent.",
  ];
  if (o.redeem_by) {
    lines.push(`Please activate the key before ${new Date(o.redeem_by * 1000).toISOString().slice(0, 10)}; after that date it can no longer be used.`);
  }
  lines.push(
    "",
    "How to activate:",
    `  1. Install ${product}${env.DOWNLOAD_URL ? " from the download link below" : ""} and open it.`,
    "  2. On the license screen, paste the key above and click Activate.",
    "  3. The key binds to that computer (an internet connection is needed once).",
    "",
    "Please keep this key private: it can be used on one computer only.",
  );
  if (env.DOWNLOAD_URL) lines.push("", `Download: ${env.DOWNLOAD_URL}`);
  if (env.SUPPORT_EMAIL) lines.push("", `Need help or want to move the license to a new computer? Contact ${env.SUPPORT_EMAIL}.`);
  lines.push("", "Best regards,", publisher);
  return { subject: `Your ${product} license key`, body: lines.join("\n") };
}

export async function sendViaResend(
  env: Env,
  to: string,
  r: Rendered,
  fetchImpl: typeof fetch = fetch,
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await fetchImpl("https://api.resend.com/emails", {
      method: "POST",
      headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, "content-type": "application/json" },
      body: JSON.stringify({ from: env.FROM_EMAIL, to: [to], subject: r.subject, text: r.body }),
    });
    if (!res.ok) {
      const t = (await res.text().catch(() => "")).slice(0, 200);
      return { ok: false, error: `provider ${res.status}: ${t}`.replace(/(?:LGEN|LOUT)[-0-9A-Za-z]+/g, "[key]") };
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String((e as Error)?.message ?? e).slice(0, 200) };
  }
}

export interface EmailOutcome {
  mode: "template" | "resend";
  status: "prepared" | "sent" | "failed";
  to: string | null;
  subject: string;
  body: string;
  error?: string;
}

/** Prepare (template mode) or send (provider mode) the key mail and record it in email_log. */
export async function deliverKey(
  env: Env,
  lic: Pick<LicenseRow, "id" | "plan" | "term_seconds" | "redeem_by" | "customer_name" | "customer_email">,
  key: string,
  to: string | null,
  fetchImpl: typeof fetch = fetch,
): Promise<EmailOutcome> {
  const rendered = renderKeyEmail(env, { key, plan: lic.plan, term_seconds: lic.term_seconds, redeem_by: lic.redeem_by, customer_name: lic.customer_name });
  const now = nowSec();
  let outcome: EmailOutcome;
  if (providerConfigured(env) && to) {
    const r = await sendViaResend(env, to, rendered, fetchImpl);
    outcome = { mode: "resend", status: r.ok ? "sent" : "failed", to, ...rendered, error: r.error };
    if (r.ok) {
      await env.DB.prepare("UPDATE licenses SET emailed_at = ?2, emailed_to = ?3 WHERE id = ?1").bind(lic.id, now, to).run();
    }
  } else {
    outcome = { mode: "template", status: "prepared", to, ...rendered };
  }
  await env.DB.prepare(
    "INSERT INTO email_log (ts, license_id, to_email, mode, status, error, subject) VALUES (?1,?2,?3,?4,?5,?6,?7)",
  )
    .bind(now, lic.id, to, outcome.mode, outcome.status, outcome.error ?? null, rendered.subject)
    .run();
  if (outcome.status === "failed") log("warn", "email send failed", { license: lic.id, err: outcome.error });
  return outcome;
}
