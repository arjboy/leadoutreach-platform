import { businessContext, callProvider, loadKey } from "../ai";
import { crudRouter } from "../crud";
import { meterIfConfigured, recordUsage } from "../entitlements";
import { readBody, wsIdOf } from "../gate";
import { json } from "../util";
import { NODE_TYPES, PIPELINES, runWorkflow, validateGraph } from "../workflow";

const workflows = crudRouter({
  table: "workflows",
  feature: "workflows",
  fields: [
    { name: "name", kind: "string", max: 200, required: true },
    { name: "status", kind: "enum", values: ["draft", "active"], default: "draft" },
    { name: "trigger_kind", kind: "enum", values: ["manual", "lead_created"], default: "manual" },
    { name: "graph", kind: "json", maxBytes: 100000, default: '{"nodes":[],"edges":[]}' },
  ],
  validate: (v) => {
    const err = validateGraph(JSON.parse(String(v.graph)));
    if (err) return err;
    if (v.status === "active" && JSON.parse(String(v.graph)).nodes.length === 0) return "An active workflow needs at least one node";
    return null;
  },
});

// POST /:id/run { lead_id }
workflows.post("/:id/run", async (c) => {
  const wf = await c.env.DB.prepare(`SELECT id, workspace_id, graph FROM workflows WHERE id = ?1 AND workspace_id = ?2`)
    .bind(c.req.param("id"), wsIdOf(c))
    .first<{ id: string; workspace_id: string; graph: string }>();
  if (!wf) return json({ error: "Not found" }, 404);
  const body = await readBody(c);
  const leadId = typeof body?.lead_id === "string" ? body.lead_id : "";
  if (!leadId) return json({ error: "lead_id is required" }, 400);
  const lead = await c.env.DB.prepare(`SELECT id FROM leads WHERE id = ?1 AND workspace_id = ?2`).bind(leadId, wsIdOf(c)).first();
  if (!lead) return json({ error: "Lead not found" }, 404);
  return json(await runWorkflow(c.env, wf, leadId, c.get("ws").user.id));
});

workflows.get("/:id/runs", async (c) => {
  const rows = await c.env.DB.prepare(`SELECT id, lead_id, status, log, ts FROM workflow_runs WHERE workflow_id = ?1 AND workspace_id = ?2 ORDER BY ts DESC LIMIT 50`)
    .bind(c.req.param("id"), wsIdOf(c))
    .all();
  return json({ items: (rows.results ?? []).map((r: any) => ({ ...r, log: JSON.parse(r.log) })) });
});

// POST /generate { description } -- the AI builder: turns a description into a graph the user reviews and
// saves themselves. Uses the workspace's own AI key; nothing is saved here.
workflows.post("/generate", async (c) => {
  const body = await readBody(c);
  const description = typeof body?.description === "string" ? body.description.trim() : "";
  if (!description || description.length > 2000) return json({ error: "description is required (max 2000 characters)" }, 400);
  const ws = wsIdOf(c);
  const key = await loadKey(c.env, ws);
  if (!key) return json({ error: "Add your own AI provider key in Settings → AI first", code: "no_key" }, 409);
  const meter = await meterIfConfigured(c.env, ws, "ai_requests");
  if (!meter.ok) return json({ error: "AI requests aren't available on your plan right now", code: meter.reason }, 402);
  const seqs = await c.env.DB.prepare(`SELECT id, name FROM sequences WHERE workspace_id = ?1 LIMIT 20`).bind(ws).all<{ id: string; name: string }>();
  const system = [
    "You convert a description into a JSON workflow graph. Reply with ONLY a JSON object {\"nodes\":[...],\"edges\":[...]}.",
    `Node types: ${NODE_TYPES.join(", ")}. Exactly one "trigger" node. Each node: {"id":"n1","type":"...","data":{...},"position":{"x":0,"y":0}}.`,
    `Data: create_task {title, due_in_days?}; set_pipeline {pipeline: one of ${PIPELINES.join("|")}}; add_note {note}; enroll_sequence {sequence_id} (only from the list below); ai_note {prompt}; condition {field: pipeline|niche|city|has_email|has_phone, op: eq|neq|contains, value}.`,
    `Edges: {"source","target"}; condition edges use "sourceHandle":"true" or "false". Lay nodes out top to bottom, ~120px apart.`,
    `Available sequences: ${JSON.stringify(seqs.results ?? [])}`,
    await businessContext(c.env, ws),
  ].join("\n");
  const r = await callProvider(key.provider, key.apiKey, key.model, system, [{ role: "user", content: description }]);
  if (!r.ok) {
    const def = await c.env.DB.prepare(`SELECT 1 AS x FROM usage_metrics WHERE key = 'ai_requests' AND active = 1`).first();
    if (def) await recordUsage(c.env, ws, "ai_requests", -1);
    return json({ error: r.error, code: "provider_error" }, r.status === 401 || r.status === 403 ? 400 : 502);
  }
  const m = r.text.match(/\{[\s\S]*\}/);
  let graph: unknown = null;
  try {
    graph = m ? JSON.parse(m[0]) : null;
  } catch {}
  const err = graph ? validateGraph(graph) : "The AI didn't return a graph";
  if (err) return json({ error: `The AI's workflow wasn't valid (${err}). Try rephrasing.`, code: "invalid_graph" }, 422);
  return json({ graph });
});

export default workflows;
