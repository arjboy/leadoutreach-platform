import { businessContext, callProvider, loadKey } from "./ai";
import { meterIfConfigured, recordUsage } from "./entitlements";
import type { Env } from "./types";
import { newId } from "./util";

export const NODE_TYPES = ["trigger", "create_task", "set_pipeline", "add_note", "enroll_sequence", "condition", "ai_note"] as const;
export const PIPELINES = ["new", "contacted", "replied", "interested", "qualified", "meeting", "proposal", "won", "lost"];
const COND_FIELDS = ["pipeline", "niche", "city", "has_email", "has_phone"];
const COND_OPS = ["eq", "neq", "contains"];

export interface GNode { id: string; type: string; data: Record<string, unknown>; position?: { x: number; y: number } }
export interface GEdge { id?: string; source: string; target: string; sourceHandle?: string | null }
export interface Graph { nodes: GNode[]; edges: GEdge[] }

/** Structural validation only; returns an error string or null. */
export function validateGraph(g: unknown): string | null {
  if (!g || typeof g !== "object") return "graph must be an object";
  const { nodes, edges } = g as Graph;
  if (!Array.isArray(nodes) || !Array.isArray(edges)) return "graph needs nodes and edges arrays";
  if (nodes.length > 50 || edges.length > 100) return "graph is too large (max 50 nodes / 100 edges)";
  const ids = new Set<string>();
  let triggers = 0;
  for (const n of nodes) {
    if (!n || typeof n.id !== "string" || !n.id || ids.has(n.id)) return "every node needs a unique string id";
    ids.add(n.id);
    if (!(NODE_TYPES as readonly string[]).includes(n.type)) return `unknown node type: ${String(n.type)}`;
    const d = (n.data ?? {}) as Record<string, unknown>;
    if (n.type === "trigger") triggers++;
    if (n.type === "create_task" && (typeof d.title !== "string" || !d.title.trim())) return "create_task needs a title";
    if (n.type === "set_pipeline" && !PIPELINES.includes(String(d.pipeline))) return "set_pipeline needs a valid pipeline";
    if (n.type === "add_note" && (typeof d.note !== "string" || !d.note.trim())) return "add_note needs a note";
    if (n.type === "enroll_sequence" && typeof d.sequence_id !== "string") return "enroll_sequence needs a sequence_id";
    if (n.type === "ai_note" && (typeof d.prompt !== "string" || !d.prompt.trim())) return "ai_note needs a prompt";
    if (n.type === "condition") {
      if (!COND_FIELDS.includes(String(d.field)) || !COND_OPS.includes(String(d.op))) return "condition needs a valid field and op";
    }
  }
  if (nodes.length > 0 && triggers !== 1) return "a workflow needs exactly one trigger node";
  for (const e of edges) {
    if (!e || !ids.has(e.source) || !ids.has(e.target)) return "edge references a missing node";
  }
  return null;
}

interface LeadRow { id: string; name: string; company: string; email: string; phone: string; city: string; niche: string; pipeline: string }

function evalCondition(d: Record<string, unknown>, lead: LeadRow): boolean {
  const field = String(d.field);
  const value = String(d.value ?? "");
  let actual: string;
  if (field === "has_email") actual = lead.email ? "true" : "false";
  else if (field === "has_phone") actual = lead.phone ? "true" : "false";
  else actual = String((lead as any)[field] ?? "");
  const a = actual.toLowerCase();
  const v = value.toLowerCase();
  if (d.op === "eq") return a === v;
  if (d.op === "neq") return a !== v;
  return a.includes(v);
}

export interface RunLog { node: string; type: string; ok: boolean; detail: string }

export async function runWorkflow(
  env: Env,
  wf: { id: string; workspace_id: string; graph: string },
  leadId: string,
  actorUserId: string | null,
): Promise<{ status: "succeeded" | "failed"; log: RunLog[] }> {
  const ws = wf.workspace_id;
  const log: RunLog[] = [];
  let graph: Graph;
  try {
    graph = JSON.parse(wf.graph);
  } catch {
    return { status: "failed", log: [{ node: "-", type: "-", ok: false, detail: "invalid graph" }] };
  }
  const lead = await env.DB.prepare(`SELECT id, name, company, email, phone, city, niche, pipeline FROM leads WHERE id = ?1 AND workspace_id = ?2`)
    .bind(leadId, ws)
    .first<LeadRow>();
  if (!lead) return { status: "failed", log: [{ node: "-", type: "-", ok: false, detail: "lead not found" }] };

  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const next = (id: string, handle?: string) =>
    graph.edges.filter((e) => e.source === id && (handle === undefined || (e.sourceHandle ?? null) === handle || (!e.sourceHandle && handle === "true"))).map((e) => e.target);

  const queue: string[] = graph.nodes.filter((n) => n.type === "trigger").map((n) => n.id);
  let steps = 0;
  let failed = false;
  const visited = new Set<string>();
  while (queue.length && steps < 50) {
    const id = queue.shift()!;
    if (visited.has(id)) continue;
    visited.add(id);
    steps++;
    const node = byId.get(id);
    if (!node) continue;
    const d = node.data ?? {};
    const ts = new Date().toISOString();
    try {
      switch (node.type) {
        case "trigger":
          log.push({ node: id, type: node.type, ok: true, detail: "started" });
          queue.push(...next(id));
          break;
        case "create_task": {
          const due = Number.isInteger(d.due_in_days) ? new Date(Date.now() + (d.due_in_days as number) * 86400000).toISOString() : null;
          await env.DB.prepare(`INSERT INTO lead_tasks (id, lead_id, workspace_id, title, due_at, done, created_by, created_at) VALUES (?1, ?2, ?3, ?4, ?5, 0, ?6, ?7)`)
            .bind(newId("task"), lead.id, ws, String(d.title).slice(0, 300), due, actorUserId, ts)
            .run();
          await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'task_created', ?3, ?4, ?5)`)
            .bind(lead.id, ws, `workflow: ${String(d.title).slice(0, 200)}`, actorUserId, ts)
            .run();
          log.push({ node: id, type: node.type, ok: true, detail: `task "${String(d.title)}" created` });
          queue.push(...next(id));
          break;
        }
        case "set_pipeline": {
          const to = String(d.pipeline);
          await env.DB.prepare(`UPDATE leads SET pipeline = ?3, updated_at = ?4 WHERE id = ?1 AND workspace_id = ?2`).bind(lead.id, ws, to, ts).run();
          await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'pipeline_changed', ?3, ?4, ?5)`)
            .bind(lead.id, ws, `${lead.pipeline} -> ${to} (workflow)`, actorUserId, ts)
            .run();
          lead.pipeline = to;
          log.push({ node: id, type: node.type, ok: true, detail: `pipeline set to ${to}` });
          queue.push(...next(id));
          break;
        }
        case "add_note": {
          await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'note_added', ?3, ?4, ?5)`)
            .bind(lead.id, ws, String(d.note).slice(0, 2000), actorUserId, ts)
            .run();
          log.push({ node: id, type: node.type, ok: true, detail: "note added" });
          queue.push(...next(id));
          break;
        }
        case "enroll_sequence": {
          const seq = await env.DB.prepare(`SELECT id FROM sequences WHERE id = ?1 AND workspace_id = ?2`).bind(String(d.sequence_id), ws).first();
          const first = seq ? await env.DB.prepare(`SELECT delay_days FROM sequence_steps WHERE sequence_id = ?1 AND position = 0`).bind(String(d.sequence_id)).first<{ delay_days: number }>() : null;
          if (!seq || !first) throw new Error("sequence not found or has no steps");
          if (!lead.email) throw new Error("lead has no email");
          const res = await env.DB.prepare(
            `INSERT OR IGNORE INTO sequence_enrollments (id, workspace_id, sequence_id, lead_id, status, next_position, next_run_at, created_at) VALUES (?1, ?2, ?3, ?4, 'active', 0, ?5, ?6)`,
          )
            .bind(newId("enr"), ws, String(d.sequence_id), lead.id, new Date(Date.now() + first.delay_days * 86400000).toISOString(), ts)
            .run();
          log.push({ node: id, type: node.type, ok: true, detail: res.meta.changes ? "enrolled" : "already enrolled" });
          queue.push(...next(id));
          break;
        }
        case "condition": {
          const result = evalCondition(d, lead);
          log.push({ node: id, type: node.type, ok: true, detail: `${String(d.field)} ${String(d.op)} "${String(d.value ?? "")}" -> ${result}` });
          queue.push(...next(id, result ? "true" : "false"));
          break;
        }
        case "ai_note": {
          const key = await loadKey(env, ws);
          if (!key) throw new Error("no AI key configured for this workspace");
          const meter = await meterIfConfigured(env, ws, "ai_requests");
          if (!meter.ok) throw new Error("AI usage limit/entitlement blocked");
          const ctx = await businessContext(env, ws);
          const r = await callProvider(key.provider, key.apiKey, key.model, `You help a sales team. Reply briefly.${ctx ? `\n${ctx}` : ""}`, [
            { role: "user", content: `${String(d.prompt)}\n\nLead: ${lead.name}${lead.company ? `, ${lead.company}` : ""}${lead.city ? `, ${lead.city}` : ""}${lead.niche ? `, ${lead.niche}` : ""}` },
          ]);
          if (!r.ok) {
            const def = await env.DB.prepare(`SELECT 1 AS x FROM usage_metrics WHERE key = 'ai_requests' AND active = 1`).first();
            if (def) await recordUsage(env, ws, "ai_requests", -1);
            throw new Error(r.error);
          }
          await env.DB.prepare(`INSERT INTO lead_activity (lead_id, workspace_id, kind, detail, actor_user_id, ts) VALUES (?1, ?2, 'note_added', ?3, ?4, ?5)`)
            .bind(lead.id, ws, `AI: ${r.text.slice(0, 1800)}`, actorUserId, ts)
            .run();
          log.push({ node: id, type: node.type, ok: true, detail: "AI note added" });
          queue.push(...next(id));
          break;
        }
      }
    } catch (e) {
      failed = true;
      log.push({ node: id, type: node.type, ok: false, detail: String((e as Error).message ?? e).slice(0, 300) });
      // a failed node stops its own branch only
    }
  }
  const status = failed ? "failed" : "succeeded";
  await env.DB.prepare(`INSERT INTO workflow_runs (id, workspace_id, workflow_id, lead_id, status, log, ts) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)`)
    .bind(newId("run"), ws, wf.id, leadId, status, JSON.stringify(log), new Date().toISOString())
    .run();
  return { status, log };
}

/** Runs every active lead_created workflow of the workspace for a freshly created lead. Never throws. */
export async function fireLeadCreated(env: Env, workspaceId: string, leadId: string, actorUserId: string | null) {
  try {
    const wfs = await env.DB.prepare(`SELECT id, workspace_id, graph FROM workflows WHERE workspace_id = ?1 AND status = 'active' AND trigger_kind = 'lead_created'`)
      .bind(workspaceId)
      .all<{ id: string; workspace_id: string; graph: string }>();
    for (const wf of wfs.results ?? []) await runWorkflow(env, wf, leadId, actorUserId);
  } catch (e) {
    console.error(JSON.stringify({ level: "error", msg: "lead_created workflows failed", error: String(e) }));
  }
}
