import { providerConfigured, trySend } from "./email";
import { featureAllowed, meterIfConfigured, recordUsage } from "./entitlements";
import type { Env } from "./types";

const RETRY_MS = 3600 * 1000;

export function renderTemplate(t: string, lead: { name: string; company: string; city: string; niche: string }): string {
  return t
    .replace(/\{\{\s*name\s*\}\}/gi, lead.name || "there")
    .replace(/\{\{\s*company\s*\}\}/gi, lead.company || lead.name || "your business")
    .replace(/\{\{\s*city\s*\}\}/gi, lead.city)
    .replace(/\{\{\s*niche\s*\}\}/gi, lead.niche);
}

export interface RunResult {
  processed: number;
  sent: number;
  failed: number;
  reason?: "email_not_configured";
}

/**
 * Sends every due sequence step (workspaceId = null => all workspaces, used by the cron trigger). Honest by
 * construction: with no email provider configured nothing is sent, logged as sent, or advanced.
 */
export async function processDue(env: Env, workspaceId: string | null, limit = 50): Promise<RunResult> {
  if (!providerConfigured(env)) return { processed: 0, sent: 0, failed: 0, reason: "email_not_configured" };
  const now = new Date();
  const nowIso = now.toISOString();
  const due = await env.DB.prepare(
    `SELECT e.id AS id, e.workspace_id AS workspace_id, e.sequence_id AS sequence_id, e.lead_id AS lead_id, e.next_position AS pos
     FROM sequence_enrollments e JOIN sequences s ON s.id = e.sequence_id
     WHERE e.status = 'active' AND s.status = 'active' AND e.next_run_at <= ?1 ${workspaceId ? "AND e.workspace_id = ?3" : ""}
     ORDER BY e.next_run_at ASC LIMIT ?2`,
  )
    .bind(...(workspaceId ? [nowIso, limit, workspaceId] : [nowIso, limit]))
    .all<{ id: string; workspace_id: string; sequence_id: string; lead_id: string; pos: number }>();

  const result: RunResult = { processed: 0, sent: 0, failed: 0 };
  const allowed = new Map<string, boolean>();
  for (const e of due.results ?? []) {
    if (!allowed.has(e.workspace_id)) allowed.set(e.workspace_id, await featureAllowed(env, e.workspace_id, "outreach"));
    if (!allowed.get(e.workspace_id)) continue;

    const step = await env.DB.prepare(`SELECT position, delay_days, subject, body FROM sequence_steps WHERE sequence_id = ?1 AND position = ?2`)
      .bind(e.sequence_id, e.pos)
      .first<{ position: number; delay_days: number; subject: string; body: string }>();
    if (!step) {
      await env.DB.prepare(`UPDATE sequence_enrollments SET status = 'completed', next_run_at = NULL WHERE id = ?1`).bind(e.id).run();
      continue;
    }
    const lead = await env.DB.prepare(`SELECT name, company, city, niche, email, pipeline FROM leads WHERE id = ?1 AND workspace_id = ?2`)
      .bind(e.lead_id, e.workspace_id)
      .first<{ name: string; company: string; city: string; niche: string; email: string; pipeline: string }>();
    result.processed++;
    const ts = new Date().toISOString();
    const log = (status: "sent" | "failed" | "skipped", error: string, subject: string, body: string) =>
      env.DB.prepare(
        `INSERT INTO outreach_messages (workspace_id, lead_id, sequence_id, channel, to_addr, subject, body, status, error, ts) VALUES (?1, ?2, ?3, 'email', ?4, ?5, ?6, ?7, ?8, ?9)`,
      )
        .bind(e.workspace_id, e.lead_id, e.sequence_id, lead?.email ?? "", subject, body, status, error, ts)
        .run();

    if (!lead || !lead.email) {
      await log("skipped", "lead has no email", step.subject, step.body);
      await env.DB.prepare(`UPDATE sequence_enrollments SET status = 'stopped', next_run_at = NULL WHERE id = ?1`).bind(e.id).run();
      continue;
    }
    // Stop sequences once the lead has engaged.
    if (["replied", "interested", "qualified", "meeting", "proposal", "won", "lost"].includes(lead.pipeline)) {
      await env.DB.prepare(`UPDATE sequence_enrollments SET status = 'stopped', next_run_at = NULL WHERE id = ?1`).bind(e.id).run();
      continue;
    }
    const meter = await meterIfConfigured(env, e.workspace_id, "emails");
    if (!meter.ok) {
      await log("failed", meter.reason === "limit_reached" ? "email limit reached" : "emails not included in plan", step.subject, step.body);
      result.failed++;
      await env.DB.prepare(`UPDATE sequence_enrollments SET next_run_at = ?2 WHERE id = ?1`).bind(e.id, new Date(Date.now() + RETRY_MS).toISOString()).run();
      continue;
    }
    const subject = renderTemplate(step.subject, lead);
    const body = renderTemplate(step.body, lead);
    const sent = await trySend(env, lead.email, { subject, body });
    if (!sent.sent) {
      await recordUsageRefund(env, e.workspace_id);
      await log("failed", sent.reason ?? "send_failed", subject, body);
      result.failed++;
      await env.DB.prepare(`UPDATE sequence_enrollments SET next_run_at = ?2 WHERE id = ?1`).bind(e.id, new Date(Date.now() + RETRY_MS).toISOString()).run();
      continue;
    }
    await log("sent", "", subject, body);
    result.sent++;
    if (lead.pipeline === "new") {
      await env.DB.prepare(`UPDATE leads SET pipeline = 'contacted', updated_at = ?2 WHERE id = ?1`).bind(e.lead_id, ts).run();
      await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'pipeline_changed', 'new -> contacted (outreach sent)', NULL, ?3)`)
        .bind(e.lead_id, e.workspace_id, ts)
        .run();
    }
    await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'outreach_sent', ?3, NULL, ?4)`)
      .bind(e.lead_id, e.workspace_id, subject.slice(0, 200), ts)
      .run();
    const nextStep = await env.DB.prepare(`SELECT delay_days FROM sequence_steps WHERE sequence_id = ?1 AND position = ?2`)
      .bind(e.sequence_id, e.pos + 1)
      .first<{ delay_days: number }>();
    if (nextStep) {
      await env.DB.prepare(`UPDATE sequence_enrollments SET next_position = ?2, next_run_at = ?3 WHERE id = ?1`)
        .bind(e.id, e.pos + 1, new Date(Date.now() + nextStep.delay_days * 86400000).toISOString())
        .run();
    } else {
      await env.DB.prepare(`UPDATE sequence_enrollments SET status = 'completed', next_position = ?2, next_run_at = NULL WHERE id = ?1`).bind(e.id, e.pos + 1).run();
    }
  }
  return result;
}

async function recordUsageRefund(env: Env, workspaceId: string) {
  const def = await env.DB.prepare(`SELECT 1 AS x FROM usage_metrics WHERE key = 'emails' AND active = 1`).first();
  if (def) await recordUsage(env, workspaceId, "emails", -1);
}
