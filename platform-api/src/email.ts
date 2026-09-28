// Resend adapter, mirroring license-worker's src/email.ts shape: `providerConfigured` gates on both
// RESEND_API_KEY and FROM_EMAIL being set; neither is configured in production yet, on purpose, so the
// auth routes must honestly report "not sent" rather than pretend an email went out.
import type { Env } from "./types";
import { log } from "./util";

export interface Rendered {
  subject: string;
  body: string;
}

export function providerConfigured(env: Env): boolean {
  return !!(env.RESEND_API_KEY && env.FROM_EMAIL);
}

export function renderVerifyEmail(link: string): Rendered {
  return {
    subject: "Verify your email address",
    body: [
      "Please confirm your email address by opening the link below:",
      "",
      link,
      "",
      "This link expires in 24 hours. If you did not create this account, you can ignore this email.",
    ].join("\n"),
  };
}

export function renderPasswordResetEmail(link: string): Rendered {
  return {
    subject: "Reset your password",
    body: [
      "We received a request to reset your password. Open the link below to choose a new one:",
      "",
      link,
      "",
      "This link expires in 1 hour and can only be used once. If you did not request this, you can",
      "safely ignore this email -- your password will not be changed.",
    ].join("\n"),
  };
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
      return { ok: false, error: `provider ${res.status}: ${t}` };
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: String((e as Error)?.message ?? e).slice(0, 200) };
  }
}

/** Sends when the provider is configured; otherwise honestly reports it couldn't (never a fake success).
 * Never logs the token/link/subject body -- only enough to know something was attempted. */
export async function trySend(
  env: Env,
  to: string,
  r: Rendered,
  fetchImpl: typeof fetch = fetch,
): Promise<{ sent: boolean; reason?: "email_not_configured" | "send_failed" }> {
  if (!providerConfigured(env)) {
    log("warn", "email not sent: provider not configured (RESEND_API_KEY/FROM_EMAIL unset)", {
      to_domain: to.split("@")[1] ?? "",
    });
    return { sent: false, reason: "email_not_configured" };
  }
  const result = await sendViaResend(env, to, r, fetchImpl);
  if (!result.ok) {
    log("warn", "email send failed", { to_domain: to.split("@")[1] ?? "", error: result.error });
    return { sent: false, reason: "send_failed" };
  }
  return { sent: true };
}
