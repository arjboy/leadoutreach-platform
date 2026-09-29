import { Hono } from "hono";
import type { Env } from "../types";
import { json, newId } from "../util";
import { fireLeadCreated } from "../workflow";
import { requireWorkspaceMember } from "../workspace";
import type { WorkspaceContext } from "../workspace";

type Vars = { ws: WorkspaceContext };

const PIPELINES = [
  "new",
  "contacted",
  "replied",
  "interested",
  "qualified",
  "meeting",
  "proposal",
  "won",
  "lost",
] as const;
type Pipeline = (typeof PIPELINES)[number];

// leads: mounted at /api/workspaces/:workspaceId/leads
// tasksRouter: mounted at /api/workspaces/:workspaceId/tasks (the workspace-wide "all my tasks" view)
const leads = new Hono<{ Bindings: Env; Variables: Vars }>();
const tasksRouter = new Hono<{ Bindings: Env; Variables: Vars }>();

// -------------------------------------------------------------------------------------------------
// Shared helpers
// -------------------------------------------------------------------------------------------------

async function readJson(req: Request): Promise<Record<string, unknown> | null> {
  try {
    const body = await req.json();
    return body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  } catch {
    return null;
  }
}

/** The sub-routers below are mounted under /api/workspaces/:workspaceId/... via app.route() in index.ts, so
 * the :workspaceId param isn't known to their own route definitions -- c.req.param() types it as possibly
 * undefined. wsGate has already 403'd any request without a valid, member-checked workspaceId by the time a
 * route handler runs, so this is always a real string here. */
function wsId(c: import("hono").Context): string {
  return c.req.param("workspaceId") ?? "";
}

function pagination(c: import("hono").Context): { limit: number; offset: number } {
  const limitRaw = Number(c.req.query("limit"));
  const offsetRaw = Number(c.req.query("offset"));
  const limit = Number.isFinite(limitRaw) && limitRaw > 0 ? Math.min(Math.floor(limitRaw), 200) : 50;
  const offset = Number.isFinite(offsetRaw) && offsetRaw >= 0 ? Math.floor(offsetRaw) : 0;
  return { limit, offset };
}

/** Digits only -- the loose dedupe key stored in leads.phone_norm. */
function normalizePhone(phone: string): string {
  return phone.replace(/\D+/g, "");
}

/** Escapes LIKE metacharacters in user input so a search for a literal "%" or "_" doesn't act as a wildcard.
 * Paired with `LIKE ... ESCAPE '\'` at the call site. */
function escapeLike(s: string): string {
  return s.replace(/[\\%_]/g, (ch) => "\\" + ch);
}

type StringFieldResult = { present: boolean; ok: true; value: string } | { present: true; ok: false; error: string };

/** Validates an optional string body field: must be a string if present, trimmed, capped at `max` chars. */
function optionalString(body: Record<string, unknown>, key: string, max: number): StringFieldResult {
  if (!(key in body) || body[key] === undefined) return { present: false, ok: true, value: "" };
  const v = body[key];
  if (typeof v !== "string") return { present: true, ok: false, error: `${key} must be a string` };
  const trimmed = v.trim();
  if (trimmed.length > max) return { present: true, ok: false, error: `${key} must be ${max} characters or fewer` };
  return { present: true, ok: true, value: trimmed };
}

type NumberFieldResult =
  | { present: boolean; ok: true; value: number | null }
  | { present: true; ok: false; error: string };

/** Validates an optional numeric body field (or explicit null to clear it). */
function optionalNumber(
  body: Record<string, unknown>,
  key: string,
  opts: { integer?: boolean; min?: number; max?: number },
): NumberFieldResult {
  if (!(key in body) || body[key] === undefined) return { present: false, ok: true, value: null };
  const v = body[key];
  if (v === null) return { present: true, ok: true, value: null };
  if (typeof v !== "number" || Number.isNaN(v)) return { present: true, ok: false, error: `${key} must be a number` };
  if (opts.integer && !Number.isInteger(v)) return { present: true, ok: false, error: `${key} must be an integer` };
  if (opts.min !== undefined && v < opts.min) return { present: true, ok: false, error: `${key} must be ${opts.min} or greater` };
  if (opts.max !== undefined && v > opts.max) return { present: true, ok: false, error: `${key} must be ${opts.max} or less` };
  return { present: true, ok: true, value: v };
}

function isUniqueConstraintError(err: unknown): boolean {
  return String(err).toUpperCase().includes("UNIQUE");
}

async function phoneCollides(env: Env, workspaceId: string, phoneNorm: string, excludeLeadId?: string): Promise<boolean> {
  if (!phoneNorm) return false;
  const row = excludeLeadId
    ? await env.DB.prepare(`SELECT id FROM leads WHERE workspace_id = ?1 AND phone_norm = ?2 AND id != ?3`)
        .bind(workspaceId, phoneNorm, excludeLeadId)
        .first()
    : await env.DB.prepare(`SELECT id FROM leads WHERE workspace_id = ?1 AND phone_norm = ?2`)
        .bind(workspaceId, phoneNorm)
        .first();
  return !!row;
}

const PHONE_CONFLICT = { error: "A lead with this phone number already exists in this workspace" } as const;

// -------------------------------------------------------------------------------------------------
// Tenant-isolation middleware -- every route in both routers requires this.
// -------------------------------------------------------------------------------------------------

async function wsGate(c: import("hono").Context<{ Bindings: Env; Variables: Vars }>, next: () => Promise<void>) {
  const workspaceId = wsId(c);
  const result = await requireWorkspaceMember(c.env, c.req.raw, workspaceId);
  if (result instanceof Response) return result;
  c.set("ws", result);
  await next();
}

leads.use("*", wsGate);
tasksRouter.use("*", wsGate);

// -------------------------------------------------------------------------------------------------
// Leads CRUD
// -------------------------------------------------------------------------------------------------

// GET / -- list leads for the workspace.
leads.get("/", async (c) => {
  const env = c.env;
  const workspaceId = wsId(c);

  const pipelineParam = c.req.query("pipeline");
  let pipeline: Pipeline | undefined;
  if (pipelineParam !== undefined) {
    if (!PIPELINES.includes(pipelineParam as Pipeline)) {
      return json({ error: `pipeline must be one of: ${PIPELINES.join(", ")}` }, 400);
    }
    pipeline = pipelineParam as Pipeline;
  }

  const q = (c.req.query("q") ?? "").trim();
  const { limit, offset } = pagination(c);

  const conditions: string[] = [];
  const params: unknown[] = [];
  let n = 0;
  const bind = (v: unknown) => {
    params.push(v);
    n += 1;
    return `?${n}`;
  };

  conditions.push(`workspace_id = ${bind(workspaceId)}`);
  if (pipeline) conditions.push(`pipeline = ${bind(pipeline)}`);
  if (q) {
    const like = `%${escapeLike(q)}%`;
    const nameP = bind(like);
    const companyP = bind(like);
    const cityP = bind(like);
    const nicheP = bind(like);
    conditions.push(
      `(name LIKE ${nameP} ESCAPE '\\' OR company LIKE ${companyP} ESCAPE '\\' OR city LIKE ${cityP} ESCAPE '\\' OR niche LIKE ${nicheP} ESCAPE '\\')`,
    );
  }
  const where = conditions.join(" AND ");

  const total = await env.DB.prepare(`SELECT COUNT(*) AS c FROM leads WHERE ${where}`)
    .bind(...params)
    .first<{ c: number }>();

  const limitP = bind(limit);
  const offsetP = bind(offset);
  const rows = await env.DB.prepare(
    `SELECT * FROM leads WHERE ${where} ORDER BY created_at DESC LIMIT ${limitP} OFFSET ${offsetP}`,
  )
    .bind(...params)
    .all();

  return json({ leads: rows.results ?? [], total: total?.c ?? 0 });
});

// POST / -- create a lead (source is always 'manual' here; CSV import sets 'csv_import').
leads.post("/", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  const name = typeof body.name === "string" ? body.name.trim() : "";
  if (!name) return json({ error: "name is required" }, 400);
  if (name.length > 200) return json({ error: "name must be 200 characters or fewer" }, 400);

  const stringFields = ["company", "phone", "email", "website", "address", "city", "niche"] as const;
  const values: Record<(typeof stringFields)[number], string> = {} as any;
  for (const key of stringFields) {
    const result = optionalString(body, key, 200);
    if (!result.ok) return json({ error: result.error }, 400);
    values[key] = result.value;
  }

  const notesResult = optionalString(body, "notes", 5000);
  if (!notesResult.ok) return json({ error: notesResult.error }, 400);
  const notes = notesResult.value;

  const ratingResult = optionalNumber(body, "rating", { min: 0, max: 5 });
  if (!ratingResult.ok) return json({ error: ratingResult.error }, 400);
  const reviewsResult = optionalNumber(body, "reviews", { integer: true, min: 0 });
  if (!reviewsResult.ok) return json({ error: reviewsResult.error }, 400);
  const dealValueResult = optionalNumber(body, "deal_value", { integer: true, min: 0 });
  if (!dealValueResult.ok) return json({ error: dealValueResult.error }, 400);

  const phoneNorm = normalizePhone(values.phone);
  if (await phoneCollides(env, workspaceId, phoneNorm)) {
    return json(PHONE_CONFLICT, 409);
  }

  const id = newId("lead");
  const now = new Date().toISOString();

  try {
    await env.DB.prepare(
      `INSERT INTO leads (id, workspace_id, name, company, phone, phone_norm, email, website, address, city, niche,
         rating, reviews, source, pipeline, deal_value, notes, created_by, created_at, updated_at)
       VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, 'manual', 'new', ?14, ?15, ?16, ?17, ?17)`,
    )
      .bind(
        id,
        workspaceId,
        name,
        values.company,
        values.phone,
        phoneNorm,
        values.email,
        values.website,
        values.address,
        values.city,
        values.niche,
        ratingResult.value,
        reviewsResult.value,
        dealValueResult.value,
        notes,
        ws.user.id,
        now,
      )
      .run();
  } catch (err) {
    if (isUniqueConstraintError(err)) return json(PHONE_CONFLICT, 409);
    throw err;
  }

  await env.DB.prepare(
    `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'created', '', ?3, ?4)`,
  )
    .bind(id, workspaceId, ws.user.id, now)
    .run();

  await fireLeadCreated(env, workspaceId, id, ws.user.id);
  const lead = await env.DB.prepare(`SELECT * FROM leads WHERE id = ?1`).bind(id).first();
  return json(lead, 201);
});

// GET /:leadId -- 404 both when missing and when it belongs to a different workspace (no cross-tenant leak).
leads.get("/:leadId", async (c) => {
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");
  const lead = await c.env.DB.prepare(`SELECT * FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first();
  if (!lead) return json({ error: "Lead not found" }, 404);
  return json(lead);
});

// PUT /:leadId
leads.put("/:leadId", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");

  const row = await env.DB.prepare(`SELECT * FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first<any>();
  if (!row) return json({ error: "Lead not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let name = row.name as string;
  if ("name" in body) {
    if (typeof body.name !== "string" || !body.name.trim()) return json({ error: "name cannot be empty" }, 400);
    if (body.name.length > 200) return json({ error: "name must be 200 characters or fewer" }, 400);
    name = body.name.trim();
  }

  const stringFields = ["company", "phone", "email", "website", "address", "city", "niche"] as const;
  const values: Record<(typeof stringFields)[number], string> = {} as any;
  for (const key of stringFields) {
    const result = optionalString(body, key, 200);
    if (!result.ok) return json({ error: result.error }, 400);
    values[key] = result.present ? result.value : (row[key] as string);
  }

  const notesResult = optionalString(body, "notes", 5000);
  if (!notesResult.ok) return json({ error: notesResult.error }, 400);
  const notes = notesResult.present ? notesResult.value : (row.notes as string);

  const ratingResult = optionalNumber(body, "rating", { min: 0, max: 5 });
  if (!ratingResult.ok) return json({ error: ratingResult.error }, 400);
  const rating = ratingResult.present ? ratingResult.value : row.rating;

  const reviewsResult = optionalNumber(body, "reviews", { integer: true, min: 0 });
  if (!reviewsResult.ok) return json({ error: reviewsResult.error }, 400);
  const reviews = reviewsResult.present ? reviewsResult.value : row.reviews;

  const dealValueResult = optionalNumber(body, "deal_value", { integer: true, min: 0 });
  if (!dealValueResult.ok) return json({ error: dealValueResult.error }, 400);
  const dealValue = dealValueResult.present ? dealValueResult.value : row.deal_value;

  let pipeline = row.pipeline as Pipeline;
  let pipelineChanged = false;
  if ("pipeline" in body) {
    if (typeof body.pipeline !== "string" || !PIPELINES.includes(body.pipeline as Pipeline)) {
      return json({ error: `pipeline must be one of: ${PIPELINES.join(", ")}` }, 400);
    }
    if (body.pipeline !== row.pipeline) pipelineChanged = true;
    pipeline = body.pipeline as Pipeline;
  }

  const phoneNorm = normalizePhone(values.phone);
  if (phoneNorm !== row.phone_norm && (await phoneCollides(env, workspaceId, phoneNorm, leadId))) {
    return json(PHONE_CONFLICT, 409);
  }

  const now = new Date().toISOString();
  try {
    await env.DB.prepare(
      `UPDATE leads SET name=?2, company=?3, phone=?4, phone_norm=?5, email=?6, website=?7, address=?8, city=?9,
         niche=?10, rating=?11, reviews=?12, pipeline=?13, deal_value=?14, notes=?15, updated_at=?16 WHERE id=?1`,
    )
      .bind(
        leadId,
        name,
        values.company,
        values.phone,
        phoneNorm,
        values.email,
        values.website,
        values.address,
        values.city,
        values.niche,
        rating,
        reviews,
        pipeline,
        dealValue,
        notes,
        now,
      )
      .run();
  } catch (err) {
    if (isUniqueConstraintError(err)) return json(PHONE_CONFLICT, 409);
    throw err;
  }

  if (pipelineChanged) {
    await env.DB.prepare(
      `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'pipeline_changed', ?3, ?4, ?5)`,
    )
      .bind(leadId, workspaceId, `${row.pipeline} -> ${pipeline}`, ws.user.id, now)
      .run();
  }

  const updated = await env.DB.prepare(`SELECT * FROM leads WHERE id = ?1`).bind(leadId).first();
  return json(updated);
});

// DELETE /:leadId -- cascades to lead_activity/lead_tasks per the migration's ON DELETE CASCADE.
leads.delete("/:leadId", async (c) => {
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");
  const row = await c.env.DB.prepare(`SELECT id FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first();
  if (!row) return json({ error: "Lead not found" }, 404);
  await c.env.DB.prepare(`DELETE FROM leads WHERE id = ?1`).bind(leadId).run();
  return json({ ok: true });
});

// GET /:leadId/activity -- newest first, paginated.
leads.get("/:leadId/activity", async (c) => {
  const env = c.env;
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");

  const lead = await env.DB.prepare(`SELECT id FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first();
  if (!lead) return json({ error: "Lead not found" }, 404);

  const { limit, offset } = pagination(c);
  const rows = await env.DB.prepare(
    `SELECT id, kind, detail, actor_user_id, ts FROM lead_activity WHERE lead_id = ?1 ORDER BY ts DESC, id DESC LIMIT ?2 OFFSET ?3`,
  )
    .bind(leadId, limit, offset)
    .all();
  const total = await env.DB.prepare(`SELECT COUNT(*) AS c FROM lead_activity WHERE lead_id = ?1`)
    .bind(leadId)
    .first<{ c: number }>();

  return json({ activity: rows.results ?? [], total: total?.c ?? 0 });
});

// POST /:leadId/notes -- notes accumulate as a running history: each addition is appended to the existing
// `notes` text with a timestamp separator rather than replacing it, so earlier notes are never lost.
leads.post("/:leadId/notes", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");

  const row = await env.DB.prepare(`SELECT id, notes FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first<{ id: string; notes: string }>();
  if (!row) return json({ error: "Lead not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const note = typeof body.note === "string" ? body.note.trim() : "";
  if (!note) return json({ error: "note is required" }, 400);
  if (note.length > 5000) return json({ error: "note must be 5000 characters or fewer" }, 400);

  const now = new Date().toISOString();
  const combined = row.notes ? `${row.notes}\n\n[${now}] ${note}` : `[${now}] ${note}`;

  await env.DB.prepare(`UPDATE leads SET notes = ?2, updated_at = ?3 WHERE id = ?1`).bind(leadId, combined, now).run();
  await env.DB.prepare(
    `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'note_added', ?3, ?4, ?5)`,
  )
    .bind(leadId, workspaceId, note.slice(0, 500), ws.user.id, now)
    .run();

  const updated = await env.DB.prepare(`SELECT * FROM leads WHERE id = ?1`).bind(leadId).first();
  return json(updated);
});

// -------------------------------------------------------------------------------------------------
// Tasks -- per-lead endpoints live on the `leads` router; the workspace-wide list lives on `tasksRouter`.
// -------------------------------------------------------------------------------------------------

function validateDueAt(v: unknown): { ok: true; value: string | null } | { ok: false; error: string } {
  if (v === undefined || v === null) return { ok: true, value: null };
  if (typeof v !== "string" || Number.isNaN(Date.parse(v))) {
    return { ok: false, error: "due_at must be a valid ISO date string" };
  }
  return { ok: true, value: v };
}

// POST /:leadId/tasks
leads.post("/:leadId/tasks", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");

  const lead = await env.DB.prepare(`SELECT id FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, workspaceId)
    .first();
  if (!lead) return json({ error: "Lead not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const title = typeof body.title === "string" ? body.title.trim() : "";
  if (!title) return json({ error: "title is required" }, 400);
  if (title.length > 300) return json({ error: "title must be 300 characters or fewer" }, 400);

  const dueAtResult = validateDueAt(body.due_at);
  if (!dueAtResult.ok) return json({ error: dueAtResult.error }, 400);

  const id = newId("task");
  const now = new Date().toISOString();
  await env.DB.prepare(
    `INSERT INTO lead_tasks (id, lead_id, workspace_id, title, due_at, done, created_by, created_at)
     VALUES (?1, ?2, ?3, ?4, ?5, 0, ?6, ?7)`,
  )
    .bind(id, leadId, workspaceId, title, dueAtResult.value, ws.user.id, now)
    .run();

  await env.DB.prepare(
    `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'task_created', ?3, ?4, ?5)`,
  )
    .bind(leadId, workspaceId, title, ws.user.id, now)
    .run();

  const task = await env.DB.prepare(`SELECT * FROM lead_tasks WHERE id = ?1`).bind(id).first();
  return json(task, 201);
});

// PUT /:leadId/tasks/:taskId
leads.put("/:leadId/tasks/:taskId", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");
  const taskId = c.req.param("taskId");

  const row = await env.DB.prepare(`SELECT * FROM lead_tasks WHERE id = ?1 AND lead_id = ?2 AND workspace_id = ?3`)
    .bind(taskId, leadId, workspaceId)
    .first<any>();
  if (!row) return json({ error: "Task not found" }, 404);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);

  let title = row.title as string;
  if ("title" in body) {
    if (typeof body.title !== "string" || !body.title.trim()) return json({ error: "title cannot be empty" }, 400);
    if (body.title.length > 300) return json({ error: "title must be 300 characters or fewer" }, 400);
    title = body.title.trim();
  }

  let dueAt = row.due_at as string | null;
  if ("due_at" in body) {
    const result = validateDueAt(body.due_at);
    if (!result.ok) return json({ error: result.error }, 400);
    dueAt = result.value;
  }

  let done = row.done as number;
  let becameDone = false;
  if ("done" in body) {
    if (typeof body.done !== "boolean") return json({ error: "done must be a boolean" }, 400);
    if (body.done && !row.done) becameDone = true;
    done = body.done ? 1 : 0;
  }

  await env.DB.prepare(`UPDATE lead_tasks SET title = ?2, due_at = ?3, done = ?4 WHERE id = ?1`)
    .bind(taskId, title, dueAt, done)
    .run();

  if (becameDone) {
    const now = new Date().toISOString();
    await env.DB.prepare(
      `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'task_done', ?3, ?4, ?5)`,
    )
      .bind(leadId, workspaceId, title, ws.user.id, now)
      .run();
  }

  const updated = await env.DB.prepare(`SELECT * FROM lead_tasks WHERE id = ?1`).bind(taskId).first();
  return json(updated);
});

// DELETE /:leadId/tasks/:taskId
leads.delete("/:leadId/tasks/:taskId", async (c) => {
  const workspaceId = wsId(c);
  const leadId = c.req.param("leadId");
  const taskId = c.req.param("taskId");

  const row = await c.env.DB.prepare(`SELECT id FROM lead_tasks WHERE id = ?1 AND lead_id = ?2 AND workspace_id = ?3`)
    .bind(taskId, leadId, workspaceId)
    .first();
  if (!row) return json({ error: "Task not found" }, 404);

  await c.env.DB.prepare(`DELETE FROM lead_tasks WHERE id = ?1`).bind(taskId).run();
  return json({ ok: true });
});

// GET (workspace-wide) / -- "what do I need to do across all my leads", sorted due_at ASC NULLS LAST.
tasksRouter.get("/", async (c) => {
  const env = c.env;
  const workspaceId = wsId(c);
  const { limit, offset } = pagination(c);

  const conditions: string[] = [];
  const params: unknown[] = [];
  let n = 0;
  const bind = (v: unknown) => {
    params.push(v);
    n += 1;
    return `?${n}`;
  };

  conditions.push(`workspace_id = ${bind(workspaceId)}`);

  const doneParam = c.req.query("done");
  if (doneParam !== undefined) {
    if (doneParam !== "true" && doneParam !== "false") {
      return json({ error: "done must be 'true' or 'false'" }, 400);
    }
    conditions.push(`done = ${bind(doneParam === "true" ? 1 : 0)}`);
  }
  const where = conditions.join(" AND ");

  const total = await env.DB.prepare(`SELECT COUNT(*) AS c FROM lead_tasks WHERE ${where}`)
    .bind(...params)
    .first<{ c: number }>();

  const limitP = bind(limit);
  const offsetP = bind(offset);
  const rows = await env.DB.prepare(
    `SELECT * FROM lead_tasks WHERE ${where} ORDER BY due_at IS NULL, due_at ASC LIMIT ${limitP} OFFSET ${offsetP}`,
  )
    .bind(...params)
    .all();

  return json({ tasks: rows.results ?? [], total: total?.c ?? 0 });
});

// -------------------------------------------------------------------------------------------------
// CSV import -- POST /import (small-scale: request body capped at MAX_CSV_BYTES, no chunked/streaming
// upload pipeline; that's plenty for a reasonable lead list and keeps this a single Worker request).
// -------------------------------------------------------------------------------------------------

const IMPORT_COLUMNS = [
  "name",
  "company",
  "phone",
  "email",
  "website",
  "address",
  "city",
  "niche",
  "rating",
  "reviews",
  "notes",
] as const;
type ImportColumn = (typeof IMPORT_COLUMNS)[number];

const MAX_CSV_BYTES = 2 * 1024 * 1024; // 2MB

/**
 * Minimal RFC 4180 CSV parser: handles quoted fields, embedded commas/quotes (""), and embedded newlines
 * inside quotes. Deliberately lenient rather than throwing on malformed input (e.g. an unterminated quote at
 * EOF just consumes the remainder of the text into that final field) -- a bad CSV should degrade to "fewer
 * usable rows", never a 500.
 */
function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  let i = 0;
  const n = text.length;

  while (i < n) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i += 2;
        } else {
          inQuotes = false;
          i += 1;
        }
      } else {
        field += ch;
        i += 1;
      }
      continue;
    }

    if (ch === '"') {
      inQuotes = true;
      i += 1;
    } else if (ch === ",") {
      row.push(field);
      field = "";
      i += 1;
    } else if (ch === "\r") {
      i += 1; // swallow bare CR; CRLF is handled by this plus the following \n case
    } else if (ch === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
      i += 1;
    } else {
      field += ch;
      i += 1;
    }
  }

  // Final field/row -- handles input with no trailing newline (and an unterminated quote, leniently).
  row.push(field);
  if (row.length > 1 || row[0] !== "") rows.push(row);

  return rows;
}

leads.post("/import", async (c) => {
  const env = c.env;
  const ws = c.get("ws");
  const workspaceId = wsId(c);

  const body = await readJson(c.req.raw);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const csv = typeof body.csv === "string" ? body.csv : "";
  if (!csv.trim()) return json({ error: "csv is required" }, 400);

  const byteLen = new TextEncoder().encode(csv).length;
  if (byteLen > MAX_CSV_BYTES) {
    return json({ error: `csv is too large (max ${MAX_CSV_BYTES / (1024 * 1024)}MB per import)` }, 400);
  }

  const rows = parseCsv(csv);
  if (rows.length === 0) return json({ error: "csv has no rows" }, 400);

  const header = rows[0].map((h) => h.trim().toLowerCase());
  const colIndex: Partial<Record<ImportColumn, number>> = {};
  for (const col of IMPORT_COLUMNS) {
    const idx = header.indexOf(col);
    if (idx !== -1) colIndex[col] = idx;
  }
  if (colIndex.name === undefined) {
    return json({ error: "csv must have a 'name' column header" }, 400);
  }

  // Phones already used in this workspace (existing leads), plus phones consumed so far within this batch --
  // both dedupe sources skip the row rather than failing the whole import.
  const existingRows = await env.DB.prepare(`SELECT phone_norm FROM leads WHERE workspace_id = ?1 AND phone_norm != ''`)
    .bind(workspaceId)
    .all<{ phone_norm: string }>();
  const seenPhones = new Set((existingRows.results ?? []).map((r) => r.phone_norm));

  const errors: Array<{ row: number; reason: string }> = [];
  let imported = 0;
  let skipped = 0;
  const now = new Date().toISOString();
  const stmts: D1PreparedStatement[] = [];

  const dataRows = rows.slice(1);
  for (let i = 0; i < dataRows.length; i++) {
    const r = dataRows[i];
    const rowNum = i + 2; // header is row 1, so the first data row is row 2
    if (r.every((cell) => cell.trim() === "")) continue; // entirely blank row, e.g. trailing newline artifact

    const get = (col: ImportColumn): string => {
      const idx = colIndex[col];
      return idx === undefined ? "" : (r[idx] ?? "").trim();
    };

    const name = get("name").slice(0, 200);
    if (!name) {
      errors.push({ row: rowNum, reason: "name is required" });
      skipped += 1;
      continue;
    }

    const phoneRaw = get("phone").slice(0, 200);
    const phoneNorm = normalizePhone(phoneRaw);
    if (phoneNorm && seenPhones.has(phoneNorm)) {
      skipped += 1;
      continue;
    }

    let rating: number | null = null;
    const ratingRaw = get("rating");
    if (ratingRaw) {
      const parsed = Number(ratingRaw);
      if (!Number.isNaN(parsed) && parsed >= 0 && parsed <= 5) rating = parsed;
    }

    let reviews: number | null = null;
    const reviewsRaw = get("reviews");
    if (reviewsRaw) {
      const parsed = Number(reviewsRaw);
      if (Number.isInteger(parsed) && parsed >= 0) reviews = parsed;
    }

    const id = newId("lead");
    stmts.push(
      env.DB.prepare(
        `INSERT INTO leads (id, workspace_id, name, company, phone, phone_norm, email, website, address, city, niche,
           rating, reviews, source, pipeline, deal_value, notes, created_by, created_at, updated_at)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, 'csv_import', 'new', NULL, ?14, ?15, ?16, ?16)`,
      ).bind(
        id,
        workspaceId,
        name,
        get("company").slice(0, 200),
        phoneRaw,
        phoneNorm,
        get("email").slice(0, 200),
        get("website").slice(0, 200),
        get("address").slice(0, 200),
        get("city").slice(0, 200),
        get("niche").slice(0, 200),
        rating,
        reviews,
        get("notes").slice(0, 5000),
        ws.user.id,
        now,
      ),
    );
    stmts.push(
      env.DB.prepare(
        `INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'created', 'csv_import', ?3, ?4)`,
      ).bind(id, workspaceId, ws.user.id, now),
    );

    if (phoneNorm) seenPhones.add(phoneNorm);
    imported += 1;
  }

  if (stmts.length > 0) await env.DB.batch(stmts);

  return json({ imported, skipped, errors });
});

export { leads, tasksRouter };
