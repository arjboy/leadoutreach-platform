import { processDue } from "../outreach";
import { canManage, paging, readBody, wsIdOf, wsRouter } from "../gate";
import { providerConfigured } from "../email";
import { json, newId } from "../util";

export const sequences = wsRouter("outreach");
export const outreach = wsRouter("outreach");

const STATUSES = ["draft", "active", "paused"];

sequences.get("/", async (c) => {
  const rows = await c.env.DB.prepare(
    `SELECT s.*, (SELECT COUNT(*) FROM sequence_steps t WHERE t.sequence_id = s.id) AS step_count,
            (SELECT COUNT(*) FROM sequence_enrollments e WHERE e.sequence_id = s.id AND e.status = 'active') AS active_enrollments
     FROM sequences s WHERE s.workspace_id = ?1 ORDER BY s.created_at DESC`,
  )
    .bind(wsIdOf(c))
    .all();
  return json({ items: rows.results ?? [] });
});

sequences.post("/", async (c) => {
  const body = await readBody(c);
  const name = typeof body?.name === "string" ? body.name.trim().slice(0, 200) : "";
  if (!name) return json({ error: "name is required" }, 400);
  const id = newId("seq");
  const now = new Date().toISOString();
  await c.env.DB.prepare(`INSERT INTO sequences (id, workspace_id, name, status, created_by, created_at, updated_at) VALUES (?1, ?2, ?3, 'draft', ?4, ?5, ?5)`)
    .bind(id, wsIdOf(c), name, c.get("ws").user.id, now)
    .run();
  return json(await c.env.DB.prepare(`SELECT * FROM sequences WHERE id = ?1`).bind(id).first(), 201);
});

async function loadSeq(c: import("../gate").WsCtx, id: string) {
  return c.env.DB.prepare(`SELECT * FROM sequences WHERE id = ?1 AND workspace_id = ?2`).bind(id, wsIdOf(c)).first<{ id: string; status: string }>();
}

sequences.get("/:id", async (c) => {
  const seq = await loadSeq(c, c.req.param("id"));
  if (!seq) return json({ error: "Not found" }, 404);
  const steps = await c.env.DB.prepare(`SELECT id, position, delay_days, subject, body FROM sequence_steps WHERE sequence_id = ?1 ORDER BY position`).bind(seq.id).all();
  return json({ sequence: seq, steps: steps.results ?? [] });
});

sequences.put("/:id", async (c) => {
  const seq = await loadSeq(c, c.req.param("id"));
  if (!seq) return json({ error: "Not found" }, 404);
  const body = await readBody(c);
  if (!body) return json({ error: "Invalid request body" }, 400);
  let name: string | null = null;
  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim()) return json({ error: "name cannot be empty" }, 400);
    name = body.name.trim().slice(0, 200);
  }
  let status = seq.status;
  if ("status" in body) {
    if (typeof body.status !== "string" || !STATUSES.includes(body.status)) return json({ error: `status must be one of: ${STATUSES.join(", ")}` }, 400);
    if (body.status === "active") {
      const n = await c.env.DB.prepare(`SELECT COUNT(*) AS c FROM sequence_steps WHERE sequence_id = ?1`).bind(seq.id).first<{ c: number }>();
      if (!n?.c) return json({ error: "Add at least one step before activating" }, 400);
    }
    status = body.status;
  }
  await c.env.DB.prepare(`UPDATE sequences SET name = COALESCE(?3, name), status = ?4, updated_at = ?5 WHERE id = ?1 AND workspace_id = ?2`)
    .bind(seq.id, wsIdOf(c), name, status, new Date().toISOString())
    .run();
  return json(await loadSeq(c, seq.id));
});

// PUT /:id/steps -- replaces the whole step list.
sequences.put("/:id/steps", async (c) => {
  const seq = await loadSeq(c, c.req.param("id"));
  if (!seq) return json({ error: "Not found" }, 404);
  const body = await readBody(c);
  const steps = body?.steps;
  if (!Array.isArray(steps) || steps.length > 10) return json({ error: "steps must be an array of at most 10" }, 400);
  const clean: Array<{ delay_days: number; subject: string; body: string }> = [];
  for (const s of steps) {
    if (!s || typeof s !== "object") return json({ error: "Invalid step" }, 400);
    const d = (s as any).delay_days ?? 0;
    const subject = (s as any).subject;
    const b = (s as any).body;
    if (!Number.isInteger(d) || d < 0 || d > 365) return json({ error: "delay_days must be an integer 0-365" }, 400);
    if (typeof subject !== "string" || !subject.trim() || subject.length > 300) return json({ error: "Each step needs a subject (max 300 characters)" }, 400);
    if (typeof b !== "string" || !b.trim() || b.length > 10000) return json({ error: "Each step needs a body (max 10000 characters)" }, 400);
    clean.push({ delay_days: d, subject: subject.trim(), body: b });
  }
  await c.env.DB.batch([
    c.env.DB.prepare(`DELETE FROM sequence_steps WHERE sequence_id = ?1`).bind(seq.id),
    ...clean.map((s, i) =>
      c.env.DB.prepare(`INSERT INTO sequence_steps (id, sequence_id, workspace_id, position, delay_days, subject, body) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)`).bind(
        newId("step"), seq.id, wsIdOf(c), i, s.delay_days, s.subject, s.body,
      ),
    ),
    c.env.DB.prepare(`UPDATE sequences SET updated_at = ?2 WHERE id = ?1`).bind(seq.id, new Date().toISOString()),
  ]);
  return json({ ok: true, steps: clean.length });
});

sequences.delete("/:id", async (c) => {
  const res = await c.env.DB.prepare(`DELETE FROM sequences WHERE id = ?1 AND workspace_id = ?2`).bind(c.req.param("id"), wsIdOf(c)).run();
  if (!res.meta.changes) return json({ error: "Not found" }, 404);
  return json({ ok: true });
});

// POST /:id/enroll { lead_ids: string[] } -- only leads in this workspace that have an email are enrolled.
sequences.post("/:id/enroll", async (c) => {
  const seq = await loadSeq(c, c.req.param("id"));
  if (!seq) return json({ error: "Not found" }, 404);
  const body = await readBody(c);
  const ids = body?.lead_ids;
  if (!Array.isArray(ids) || ids.length === 0 || ids.length > 200 || ids.some((x) => typeof x !== "string")) {
    return json({ error: "lead_ids must be an array of 1-200 ids" }, 400);
  }
  const first = await c.env.DB.prepare(`SELECT delay_days FROM sequence_steps WHERE sequence_id = ?1 AND position = 0`).bind(seq.id).first<{ delay_days: number }>();
  if (!first) return json({ error: "Add at least one step before enrolling leads" }, 400);
  const runAt = new Date(Date.now() + first.delay_days * 86400000).toISOString();
  const now = new Date().toISOString();
  let enrolled = 0;
  const skipped: Array<{ lead_id: string; reason: string }> = [];
  for (const leadId of ids as string[]) {
    const lead = await c.env.DB.prepare(`SELECT id, email FROM leads WHERE id = ?1 AND workspace_id = ?2`).bind(leadId, wsIdOf(c)).first<{ id: string; email: string }>();
    if (!lead) { skipped.push({ lead_id: leadId, reason: "not found" }); continue; }
    if (!lead.email) { skipped.push({ lead_id: leadId, reason: "no email" }); continue; }
    const res = await c.env.DB.prepare(
      `INSERT OR IGNORE INTO sequence_enrollments (id, workspace_id, sequence_id, lead_id, status, next_position, next_run_at, created_at) VALUES (?1, ?2, ?3, ?4, 'active', 0, ?5, ?6)`,
    )
      .bind(newId("enr"), wsIdOf(c), seq.id, leadId, runAt, now)
      .run();
    if (res.meta.changes) enrolled++;
    else skipped.push({ lead_id: leadId, reason: "already enrolled" });
  }
  return json({ enrolled, skipped });
});

sequences.get("/:id/enrollments", async (c) => {
  const seq = await loadSeq(c, c.req.param("id"));
  if (!seq) return json({ error: "Not found" }, 404);
  const rows = await c.env.DB.prepare(
    `SELECT e.id, e.lead_id, l.name AS lead_name, l.email AS lead_email, e.status, e.next_position, e.next_run_at
     FROM sequence_enrollments e JOIN leads l ON l.id = e.lead_id WHERE e.sequence_id = ?1 AND e.workspace_id = ?2 ORDER BY e.created_at DESC LIMIT 200`,
  )
    .bind(seq.id, wsIdOf(c))
    .all();
  return json({ items: rows.results ?? [] });
});

sequences.delete("/:id/enrollments/:enrollmentId", async (c) => {
  const res = await c.env.DB.prepare(`UPDATE sequence_enrollments SET status = 'stopped', next_run_at = NULL WHERE id = ?1 AND sequence_id = ?2 AND workspace_id = ?3`)
    .bind(c.req.param("enrollmentId"), c.req.param("id"), wsIdOf(c))
    .run();
  if (!res.meta.changes) return json({ error: "Not found" }, 404);
  return json({ ok: true });
});

// ---- outreach: status, manual run, message log ----
outreach.get("/status", async (c) => json({ email_configured: providerConfigured(c.env) }));

outreach.post("/run", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can run outreach" }, 403);
  return json(await processDue(c.env, wsIdOf(c)));
});

outreach.get("/messages", async (c) => {
  const { limit, offset } = paging(c);
  const rows = await c.env.DB.prepare(
    `SELECT m.id, m.lead_id, l.name AS lead_name, m.sequence_id, m.channel, m.to_addr, m.subject, m.status, m.error, m.ts
     FROM outreach_messages m LEFT JOIN leads l ON l.id = m.lead_id WHERE m.workspace_id = ?1 ORDER BY m.id DESC LIMIT ?2 OFFSET ?3`,
  )
    .bind(wsIdOf(c), limit, offset)
    .all();
  return json({ items: rows.results ?? [] });
});
