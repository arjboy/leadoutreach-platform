import { currentPeriodStart, resolveEntitlements, usageSince } from "../entitlements";
import { providerConfigured } from "../email";
import { encryptionConfigured } from "../crypto";
import { canManage, readBody, wsIdOf, wsRouter } from "../gate";
import { json } from "../util";

const settings = wsRouter();

async function loadSettings(c: import("../gate").WsCtx) {
  const row = await c.env.DB.prepare(`SELECT brand, notifications FROM workspace_settings WHERE workspace_id = ?1`).bind(wsIdOf(c)).first<{ brand: string; notifications: string }>();
  const parse = (s?: string) => {
    try {
      return s ? JSON.parse(s) : {};
    } catch {
      return {};
    }
  };
  return { brand: parse(row?.brand), notifications: parse(row?.notifications) };
}

async function save(c: import("../gate").WsCtx, col: "brand" | "notifications", value: unknown) {
  const now = new Date().toISOString();
  await c.env.DB.prepare(
    `INSERT INTO workspace_settings (workspace_id, ${col}, updated_at) VALUES (?1, ?2, ?3)
     ON CONFLICT(workspace_id) DO UPDATE SET ${col} = ?2, updated_at = ?3`,
  )
    .bind(wsIdOf(c), JSON.stringify(value), now)
    .run();
}

settings.get("/", async (c) => json(await loadSettings(c)));

const HEX = /^#[0-9a-fA-F]{6}$/;
settings.put("/brand", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can edit the brand" }, 403);
  const body = await readBody(c);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const out: Record<string, string> = {};
  for (const [k, max] of [["tone", 200], ["description", 1000], ["logo_url", 2000], ["primary_color", 7]] as const) {
    if (k in body) {
      if (typeof body[k] !== "string") return json({ error: `${k} must be a string` }, 400);
      const v = (body[k] as string).trim();
      if (v.length > max) return json({ error: `${k} is too long` }, 400);
      if (k === "primary_color" && v && !HEX.test(v)) return json({ error: "primary_color must be a #rrggbb hex color" }, 400);
      if (k === "logo_url" && v) {
        try {
          if (!/^https?:$/.test(new URL(v).protocol)) throw new Error();
        } catch {
          return json({ error: "logo_url must be a valid http(s) URL" }, 400);
        }
      }
      out[k] = v;
    }
  }
  const cur = (await loadSettings(c)).brand;
  const next = { ...cur, ...out };
  await save(c, "brand", next);
  return json({ brand: next });
});

const NOTIF_KEYS = ["task_reminders", "weekly_digest", "outreach_replies", "product_updates"];
settings.put("/notifications", async (c) => {
  const body = await readBody(c);
  if (!body) return json({ error: "Invalid request body" }, 400);
  const cur = (await loadSettings(c)).notifications;
  const next: Record<string, boolean> = { ...cur };
  for (const [k, v] of Object.entries(body)) {
    if (!NOTIF_KEYS.includes(k) || typeof v !== "boolean") return json({ error: `Invalid preference: ${k}` }, 400);
    next[k] = v;
  }
  await save(c, "notifications", next);
  return json({ notifications: next, keys: NOTIF_KEYS, note: "Preferences are stored; no notification emails are sent until an email provider is configured." });
});

// ---- team ----
settings.get("/team", async (c) => {
  const rows = await c.env.DB.prepare(
    `SELECT u.id, u.email, u.name, m.role, m.created_at FROM workspace_members m JOIN users u ON u.id = m.user_id WHERE m.workspace_id = ?1 ORDER BY m.created_at`,
  )
    .bind(wsIdOf(c))
    .all();
  return json({ members: rows.results ?? [] });
});

const ROLES = ["admin", "member"];
// Adds an EXISTING user by email. There is no invitation email flow yet (no email provider), so the person must already have an account.
settings.post("/team", async (c) => {
  if (!canManage(c)) return json({ error: "Only workspace owners and admins can add members" }, 403);
  const body = await readBody(c);
  const email = typeof body?.email === "string" ? body.email.trim().toLowerCase() : "";
  const role = typeof body?.role === "string" ? body.role : "member";
  if (!ROLES.includes(role)) return json({ error: "role must be admin or member" }, 400);
  const user = await c.env.DB.prepare(`SELECT id, email, name FROM users WHERE email_norm = ?1`).bind(email).first<{ id: string; email: string; name: string }>();
  if (!user) return json({ error: "No account with that email yet. Ask them to sign up first, then add them." }, 404);
  const res = await c.env.DB.prepare(`INSERT OR IGNORE INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?1, ?2, ?3, ?4)`)
    .bind(wsIdOf(c), user.id, role, new Date().toISOString())
    .run();
  if (!res.meta.changes) return json({ error: "Already a member of this workspace" }, 409);
  return json({ id: user.id, email: user.email, name: user.name, role }, 201);
});

settings.put("/team/:userId", async (c) => {
  if (c.get("ws").role !== "owner") return json({ error: "Only the workspace owner can change roles" }, 403);
  const body = await readBody(c);
  const role = typeof body?.role === "string" ? body.role : "";
  if (!ROLES.includes(role)) return json({ error: "role must be admin or member" }, 400);
  const res = await c.env.DB.prepare(`UPDATE workspace_members SET role = ?3 WHERE workspace_id = ?1 AND user_id = ?2 AND role != 'owner'`)
    .bind(wsIdOf(c), c.req.param("userId"), role)
    .run();
  if (!res.meta.changes) return json({ error: "Member not found (the owner's role can't be changed)" }, 404);
  return json({ ok: true });
});

settings.delete("/team/:userId", async (c) => {
  const target = c.req.param("userId");
  const self = c.get("ws").user.id === target;
  if (!self && !canManage(c)) return json({ error: "Only workspace owners and admins can remove members" }, 403);
  const res = await c.env.DB.prepare(`DELETE FROM workspace_members WHERE workspace_id = ?1 AND user_id = ?2 AND role != 'owner'`).bind(wsIdOf(c), target).run();
  if (!res.meta.changes) return json({ error: "Member not found (the owner can't be removed)" }, 404);
  return json({ ok: true });
});

// ---- usage / billing view: what the admin configured, plus real usage ----
settings.get("/usage", async (c) => {
  const ws = wsIdOf(c);
  const ent = await resolveEntitlements(c.env, ws);
  const sub = await c.env.DB.prepare(
    `SELECT s.status, s.plan_id, p.name AS plan_name, p.price_display, p.billing_period, s.current_period_end, s.trial_ends_at
     FROM workspace_subscriptions s LEFT JOIN plans p ON p.id = s.plan_id WHERE s.workspace_id = ?1`,
  )
    .bind(ws)
    .first();
  const metrics = await c.env.DB.prepare(`SELECT key, title, unit, reset_period FROM usage_metrics WHERE active = 1 ORDER BY title`).all<{ key: string; title: string; unit: string; reset_period: "day" | "month" | "never" }>();
  const feats = await c.env.DB.prepare(`SELECT key, title FROM features WHERE active = 1 ORDER BY title`).all<{ key: string; title: string }>();
  const usage = [];
  for (const m of metrics.results ?? []) {
    const start = currentPeriodStart(m, new Date()) ?? "1970-01-01T00:00:00.000Z";
    usage.push({ ...m, used: await usageSince(c.env, ws, m.key, start), limit: m.key in ent.limits ? ent.limits[m.key] : undefined, granted: m.key in ent.limits });
  }
  return json({
    subscription: sub ?? { status: "none", plan_id: null },
    features: (feats.results ?? []).map((f) => ({ ...f, enabled: ent.features[f.key] === true })),
    usage,
  });
});

// ---- integrations: honest status of what can actually work today ----
settings.get("/integrations", async (c) => {
  const keys = await c.env.DB.prepare(`SELECT provider FROM ai_keys WHERE workspace_id = ?1`).bind(wsIdOf(c)).all<{ provider: string }>();
  return json({
    items: [
      { key: "email", title: "Email sending", status: providerConfigured(c.env) ? "connected" : "not_configured", note: providerConfigured(c.env) ? "Platform email provider is configured." : "No email provider is configured on this server, so outreach and system emails can't be sent yet." },
      { key: "ai", title: "AI provider (bring your own key)", status: (keys.results ?? []).length ? "connected" : "not_connected", providers: (keys.results ?? []).map((k) => k.provider), key_storage_ready: encryptionConfigured(c.env) },
      { key: "whatsapp", title: "WhatsApp", status: "unavailable", note: "Requires WhatsApp Business API approval; not built." },
      { key: "social", title: "Social publishing", status: "unavailable", note: "Publishing needs each network's developer approval (live domain + privacy policy). Drafts and planning work today." },
      { key: "ads", title: "Ad platforms", status: "unavailable", note: "Needs ad-platform developer approval. Ad drafts work today." },
    ],
  });
});

export default settings;
