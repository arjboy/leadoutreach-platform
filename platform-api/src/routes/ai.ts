import { businessContext, callProvider, DEFAULT_MODEL, loadKey, PROVIDERS, type Provider } from "../ai";
import { encryptionConfigured, encryptSecret } from "../crypto";
import { meterIfConfigured, recordUsage } from "../entitlements";
import { canManage, readBody, wsIdOf, wsRouter } from "../gate";
import { json } from "../util";

const ai = wsRouter("ai_assistant");
const HISTORY = 20;

// GET /keys -- provider, last4, model. The key itself is never returned.
ai.get("/keys", async (c) => {
  const rows = await c.env.DB.prepare(`SELECT provider, key_last4, model, created_at FROM ai_keys WHERE workspace_id = ?1`).bind(wsIdOf(c)).all();
  return json({ keys: rows.results ?? [], providers: PROVIDERS, defaults: DEFAULT_MODEL, encryption_configured: encryptionConfigured(c.env) });
});

ai.put("/keys/:provider", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can manage AI keys" }, 403);
  const provider = c.req.param("provider") as Provider;
  if (!PROVIDERS.includes(provider)) return json({ error: "Unknown provider" }, 400);
  if (!encryptionConfigured(c.env)) return json({ error: "Key storage isn't configured on this server yet" }, 503);
  const body = await readBody(c);
  const key = typeof body?.key === "string" ? body.key.trim() : "";
  if (key.length < 10 || key.length > 400) return json({ error: "That doesn't look like a valid API key" }, 400);
  const model = typeof body?.model === "string" && body.model.trim() ? body.model.trim().slice(0, 100) : DEFAULT_MODEL[provider];
  await c.env.DB.prepare(
    `INSERT INTO ai_keys (workspace_id, provider, key_enc, key_last4, model, created_by, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)
     ON CONFLICT(workspace_id, provider) DO UPDATE SET key_enc = ?3, key_last4 = ?4, model = ?5`,
  )
    .bind(wsIdOf(c), provider, await encryptSecret(c.env, key), key.slice(-4), model, c.get("ws").user.id, new Date().toISOString())
    .run();
  return json({ provider, key_last4: key.slice(-4), model });
});

ai.delete("/keys/:provider", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can manage AI keys" }, 403);
  await c.env.DB.prepare(`DELETE FROM ai_keys WHERE workspace_id = ?1 AND provider = ?2`).bind(wsIdOf(c), c.req.param("provider")).run();
  return json({ ok: true });
});

async function run(c: import("../gate").WsCtx, system: string, history: Array<{ role: "user" | "assistant"; content: string }>, prefer?: string) {
  const ws = wsIdOf(c);
  const key = await loadKey(c.env, ws, prefer);
  if (!key) return { res: json({ error: "Add your own AI provider key in Settings → AI to use the assistant", code: "no_key" }, 409) };
  const meter = await meterIfConfigured(c.env, ws, "ai_requests");
  if (!meter.ok) {
    return { res: json({ error: meter.reason === "limit_reached" ? "AI request limit reached for this period" : "AI requests aren't included in your plan", code: meter.reason }, 402) };
  }
  const result = await callProvider(key.provider, key.apiKey, key.model, system, history);
  if (!result.ok) {
    // A failed call must not cost usage: refund the metered unit.
    const def = await c.env.DB.prepare(`SELECT 1 AS x FROM usage_metrics WHERE key = 'ai_requests' AND active = 1`).first();
    if (def) await recordUsage(c.env, ws, "ai_requests", -1);
    return { res: json({ error: result.error, code: "provider_error" }, result.status === 401 || result.status === 403 ? 400 : 502) };
  }
  return { text: result.text };
}

const SYSTEM = "You are the AI assistant inside LeadOutreach, a lead generation, CRM and outreach platform. Be concise and practical. Only state facts you were given; if you don't know something, say so.";

// POST /chat { message } -- persisted per-user conversation.
ai.post("/chat", async (c) => {
  const body = await readBody(c);
  const message = typeof body?.message === "string" ? body.message.trim() : "";
  if (!message || message.length > 4000) return json({ error: "message is required (max 4000 characters)" }, 400);
  const ws = wsIdOf(c);
  const uid = c.get("ws").user.id;
  const prev = await c.env.DB.prepare(`SELECT role, content FROM ai_messages WHERE workspace_id = ?1 AND user_id = ?2 ORDER BY id DESC LIMIT ${HISTORY}`)
    .bind(ws, uid)
    .all<{ role: "user" | "assistant"; content: string }>();
  const history = [...(prev.results ?? [])].reverse();
  history.push({ role: "user", content: message });
  const ctx = await businessContext(c.env, ws);
  const out = await run(c, `${SYSTEM}${ctx ? `\n\nAbout the user's business:\n${ctx}` : ""}`, history);
  if (out.res) return out.res;
  const now = new Date().toISOString();
  await c.env.DB.batch([
    c.env.DB.prepare(`INSERT INTO ai_messages (workspace_id, user_id, role, content, ts) VALUES (?1, ?2, 'user', ?3, ?4)`).bind(ws, uid, message, now),
    c.env.DB.prepare(`INSERT INTO ai_messages (workspace_id, user_id, role, content, ts) VALUES (?1, ?2, 'assistant', ?3, ?4)`).bind(ws, uid, out.text, now),
  ]);
  return json({ reply: out.text });
});

ai.get("/messages", async (c) => {
  const rows = await c.env.DB.prepare(`SELECT id, role, content, ts FROM ai_messages WHERE workspace_id = ?1 AND user_id = ?2 ORDER BY id DESC LIMIT 100`)
    .bind(wsIdOf(c), c.get("ws").user.id)
    .all();
  return json({ messages: [...(rows.results ?? [])].reverse() });
});

ai.delete("/messages", async (c) => {
  await c.env.DB.prepare(`DELETE FROM ai_messages WHERE workspace_id = ?1 AND user_id = ?2`).bind(wsIdOf(c), c.get("ws").user.id).run();
  return json({ ok: true });
});

// POST /generate { kind, prompt } -- stateless one-shot for the content studio; returns text, saves nothing.
ai.post("/generate", async (c) => {
  const body = await readBody(c);
  const prompt = typeof body?.prompt === "string" ? body.prompt.trim() : "";
  const kind = typeof body?.kind === "string" ? body.kind.slice(0, 40) : "post";
  if (!prompt || prompt.length > 4000) return json({ error: "prompt is required (max 4000 characters)" }, 400);
  const ctx = await businessContext(c.env, wsIdOf(c));
  const out = await run(c, `You write marketing copy. Write a ${kind} for the user's business. Output only the copy.${ctx ? `\n\nAbout the business:\n${ctx}` : ""}`, [{ role: "user", content: prompt }]);
  if (out.res) return out.res;
  return json({ text: out.text });
});

export default ai;
