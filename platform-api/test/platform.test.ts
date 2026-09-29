import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { E, call, get, makeAdmin, post, resetDb, signupAndGetCookie } from "./helpers";

const put = (path: string, data: unknown, extra: any = {}) => call(path, { method: "PUT", body: JSON.stringify(data), ...extra });
const del = (path: string, extra: any = {}) => call(path, { method: "DELETE", ...extra });

beforeEach(async () => {
  await resetDb();
});
afterEach(() => {
  vi.unstubAllGlobals();
  E.RESEND_API_KEY = "";
  E.FROM_EMAIL = "";
});

async function two() {
  const a = await signupAndGetCookie("a@example.com");
  const b = await signupAndGetCookie("b@example.com");
  return { a, b, wsA: a.body.workspace.id as string, wsB: b.body.workspace.id as string };
}
const base = (ws: string, p: string) => `/api/workspaces/${ws}/${p}`;

describe("tenant isolation across every workspace router", () => {
  it("401 without session, 403 for a non-member, on all routers", async () => {
    const { b, wsA } = await two();
    for (const p of ["content", "media", "social", "ads", "campaigns", "sequences", "workflows", "ai/keys", "analytics", "settings", "settings/team", "settings/usage", "settings/integrations", "outreach/status", "billing/status"]) {
      expect((await get(base(wsA, p))).status, "anon " + p).toBe(401);
      expect((await get(base(wsA, p), { cookie: b.cookie })).status, "cross " + p).toBe(403);
    }
  });

  it("generic CRUD is scoped to the workspace (404 across tenants)", async () => {
    const { a, b, wsA, wsB } = await two();
    const created = await post(base(wsA, "content"), { title: "Hello", body: "World", kind: "post" }, { cookie: a.cookie });
    expect(created.status).toBe(201);
    const id = created.body.id;
    expect((await get(base(wsB, `content/${id}`), { cookie: b.cookie })).status).toBe(404);
    expect((await put(base(wsB, `content/${id}`), { title: "x" }, { cookie: b.cookie })).status).toBe(404);
    expect((await del(base(wsB, `content/${id}`), { cookie: b.cookie })).status).toBe(404);
    expect((await get(base(wsB, "content"), { cookie: b.cookie })).body.items).toEqual([]);
    const upd = await put(base(wsA, `content/${id}`), { status: "ready" }, { cookie: a.cookie });
    expect(upd.body).toMatchObject({ title: "Hello", status: "ready" });
    expect((await put(base(wsA, `content/${id}`), { status: "bogus" }, { cookie: a.cookie })).status).toBe(400);
  });

  it("validates media URLs and campaign sequence refs belong to the workspace", async () => {
    const { a, b, wsA, wsB } = await two();
    expect((await post(base(wsA, "media"), { name: "x", url: "javascript:alert(1)" }, { cookie: a.cookie })).status).toBe(400);
    expect((await post(base(wsA, "media"), { name: "logo", url: "https://example.com/a.png" }, { cookie: a.cookie })).status).toBe(201);
    const seq = await post(base(wsB, "sequences"), { name: "B seq" }, { cookie: b.cookie });
    const bad = await post(base(wsA, "campaigns"), { name: "C", sequence_id: seq.body.id }, { cookie: a.cookie });
    expect(bad.status).toBe(400);
  });
});

describe("soft feature gate (admin-defined => enforced, undefined => open)", () => {
  it("is open until the admin defines the feature, then locked until granted", async () => {
    const { a, wsA } = await two();
    expect((await get(base(wsA, "content"), { cookie: a.cookie })).status).toBe(200);
    const adm = await signupAndGetCookie("adm@example.com");
    await makeAdmin(adm.body.user.id);
    await post("/api/admin/features", { key: "content_studio", title: "Content" }, { cookie: adm.cookie });
    const locked = await get(base(wsA, "content"), { cookie: a.cookie });
    expect(locked.status).toBe(403);
    expect(locked.body.feature).toBe("content_studio");
    // override grants it
    await put(`/api/admin/workspaces/${wsA}/overrides/features/content_studio`, { enabled: true }, { cookie: adm.cookie });
    expect((await get(base(wsA, "content"), { cookie: a.cookie })).status).toBe(200);
  });
});

describe("BYOK AI", () => {
  it("stores keys encrypted, never returns them, chats via the user's key, and refunds usage on provider failure", async () => {
    const { a, b, wsA } = await two();
    expect((await post(base(wsA, "ai/chat"), { message: "hi" }, { cookie: a.cookie })).status).toBe(409); // no key
    const put1 = await put(base(wsA, "ai/keys/anthropic"), { key: "sk-ant-test-1234567890abcd" }, { cookie: a.cookie });
    expect(put1.status).toBe(200);
    expect(put1.text).not.toContain("sk-ant-test");
    const stored = await E.DB.prepare(`SELECT key_enc, key_last4 FROM ai_keys WHERE workspace_id = ?1`).bind(wsA).first<any>();
    expect(stored.key_enc).not.toContain("sk-ant");
    expect(stored.key_last4).toBe("abcd");
    const list = await get(base(wsA, "ai/keys"), { cookie: a.cookie });
    expect(JSON.stringify(list.body)).not.toContain("sk-ant");

    let seen: any = null;
    vi.stubGlobal("fetch", async (url: string, init: any) => {
      seen = { url, headers: init.headers, body: JSON.parse(init.body) };
      return new Response(JSON.stringify({ content: [{ type: "text", text: "Hello from AI" }] }), { status: 200 });
    });
    const chat = await post(base(wsA, "ai/chat"), { message: "hello" }, { cookie: a.cookie });
    expect(chat.body.reply).toBe("Hello from AI");
    expect(seen.url).toContain("api.anthropic.com");
    expect(seen.headers["x-api-key"]).toBe("sk-ant-test-1234567890abcd");
    expect((await get(base(wsA, "ai/messages"), { cookie: a.cookie })).body.messages).toHaveLength(2);
    // another workspace can't see/use it
    expect((await get(base(wsA, "ai/messages"), { cookie: b.cookie })).status).toBe(403);

    // metering: define metric + limit 1 -> second call blocked; failed provider call refunds
    const adm = await signupAndGetCookie("adm@example.com");
    await makeAdmin(adm.body.user.id);
    await post("/api/admin/usage-metrics", { key: "ai_requests", title: "AI", reset_period: "month" }, { cookie: adm.cookie });
    await put(`/api/admin/workspaces/${wsA}/overrides/limits/ai_requests`, { limit: 1 }, { cookie: adm.cookie });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ error: { message: "boom" } }), { status: 500 }));
    const failed = await post(base(wsA, "ai/generate"), { prompt: "write" }, { cookie: a.cookie });
    expect(failed.status).toBe(502);
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ content: [{ type: "text", text: "ok" }] }), { status: 200 }));
    expect((await post(base(wsA, "ai/generate"), { prompt: "write" }, { cookie: a.cookie })).status).toBe(200); // refund let this through
    expect((await post(base(wsA, "ai/generate"), { prompt: "write" }, { cookie: a.cookie })).status).toBe(402); // now at limit
  });

  it("only owners/admins manage keys", async () => {
    const { a, b, wsA } = await two();
    await E.DB.prepare(`INSERT INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?1, ?2, 'member', ?3)`).bind(wsA, b.body.user.id, new Date().toISOString()).run();
    expect((await put(base(wsA, "ai/keys/openai"), { key: "sk-openai-1234567890" }, { cookie: b.cookie })).status).toBe(403);
    expect((await put(base(wsA, "ai/keys/openai"), { key: "sk-openai-1234567890" }, { cookie: a.cookie })).status).toBe(200);
  });
});

describe("outreach sequences", () => {
  async function setup() {
    const { a, wsA } = await two();
    const lead = await post(base(wsA, "leads"), { name: "Lena", company: "Lena Bakery", email: "lena@example.com", city: "Bhopal" }, { cookie: a.cookie });
    const noEmail = await post(base(wsA, "leads"), { name: "NoMail", phone: "9999999999" }, { cookie: a.cookie });
    const seq = (await post(base(wsA, "sequences"), { name: "Intro" }, { cookie: a.cookie })).body;
    expect((await put(base(wsA, `sequences/${seq.id}`), { status: "active" }, { cookie: a.cookie })).status).toBe(400); // no steps yet
    await put(base(wsA, `sequences/${seq.id}/steps`), { steps: [{ delay_days: 0, subject: "Hi {{name}}", body: "About {{company}} in {{city}}" }, { delay_days: 3, subject: "Follow up", body: "ping" }] }, { cookie: a.cookie });
    await put(base(wsA, `sequences/${seq.id}`), { status: "active" }, { cookie: a.cookie });
    return { a, wsA, seq, lead: lead.body, noEmail: noEmail.body };
  }

  it("enrolls only leads with email and never fakes a send when email isn't configured", async () => {
    const { a, wsA, seq, lead, noEmail } = await setup();
    const en = await post(base(wsA, `sequences/${seq.id}/enroll`), { lead_ids: [lead.id, noEmail.id, "nope"] }, { cookie: a.cookie });
    expect(en.body.enrolled).toBe(1);
    expect(en.body.skipped.map((s: any) => s.reason).sort()).toEqual(["no email", "not found"]);
    const run = await post(base(wsA, "outreach/run"), {}, { cookie: a.cookie });
    expect(run.body).toMatchObject({ processed: 0, sent: 0, reason: "email_not_configured" });
    expect((await get(base(wsA, "outreach/messages"), { cookie: a.cookie })).body.items).toEqual([]);
    expect((await get(base(wsA, `sequences/${seq.id}/enrollments`), { cookie: a.cookie })).body.items[0].status).toBe("active");
  });

  it("with a provider configured: sends the rendered step, logs it, moves the lead to contacted, schedules the next step", async () => {
    const { a, wsA, seq, lead } = await setup();
    await post(base(wsA, `sequences/${seq.id}/enroll`), { lead_ids: [lead.id] }, { cookie: a.cookie });
    E.RESEND_API_KEY = "re_test";
    E.FROM_EMAIL = "hello@example.test";
    const sent: any[] = [];
    vi.stubGlobal("fetch", async (_u: string, init: any) => {
      sent.push(JSON.parse(init.body));
      return new Response("{}", { status: 200 });
    });
    const run = await post(base(wsA, "outreach/run"), {}, { cookie: a.cookie });
    expect(run.body).toMatchObject({ processed: 1, sent: 1, failed: 0 });
    expect(sent[0]).toMatchObject({ to: ["lena@example.com"], subject: "Hi Lena", text: "About Lena Bakery in Bhopal" });
    expect((await get(base(wsA, `leads/${lead.id}`), { cookie: a.cookie })).body.pipeline).toBe("contacted");
    const enr = (await get(base(wsA, `sequences/${seq.id}/enrollments`), { cookie: a.cookie })).body.items[0];
    expect(enr.next_position).toBe(1);
    // step 2 isn't due for 3 days
    expect((await post(base(wsA, "outreach/run"), {}, { cookie: a.cookie })).body.processed).toBe(0);
    // a provider failure is logged as failed and retried later, never counted as sent
    await E.DB.prepare(`UPDATE sequence_enrollments SET next_run_at = ?1`).bind(new Date(Date.now() - 1000).toISOString()).run();
    vi.stubGlobal("fetch", async () => new Response("no", { status: 500 }));
    const bad = await post(base(wsA, "outreach/run"), {}, { cookie: a.cookie });
    expect(bad.body).toMatchObject({ sent: 0, failed: 1 });
    const msgs = (await get(base(wsA, "outreach/messages"), { cookie: a.cookie })).body.items;
    expect(msgs.map((m: any) => m.status)).toEqual(["failed", "sent"]);
  });

  it("can't enroll another workspace's lead or use another workspace's sequence", async () => {
    const { a, b, wsA, wsB } = await two();
    const lead = (await post(base(wsA, "leads"), { name: "L", email: "l@example.com" }, { cookie: a.cookie })).body;
    const seq = (await post(base(wsB, "sequences"), { name: "S" }, { cookie: b.cookie })).body;
    await put(base(wsB, `sequences/${seq.id}/steps`), { steps: [{ delay_days: 0, subject: "s", body: "b" }] }, { cookie: b.cookie });
    const r = await post(base(wsB, `sequences/${seq.id}/enroll`), { lead_ids: [lead.id] }, { cookie: b.cookie });
    expect(r.body.enrolled).toBe(0);
    expect((await post(base(wsA, `sequences/${seq.id}/enroll`), { lead_ids: [lead.id] }, { cookie: a.cookie })).status).toBe(404);
  });
});

describe("workflows", () => {
  const graph = {
    nodes: [
      { id: "t", type: "trigger", data: {} },
      { id: "c", type: "condition", data: { field: "city", op: "eq", value: "Bhopal" } },
      { id: "task", type: "create_task", data: { title: "Call them", due_in_days: 1 } },
      { id: "pl", type: "set_pipeline", data: { pipeline: "contacted" } },
      { id: "note", type: "add_note", data: { note: "outside Bhopal" } },
    ],
    edges: [
      { source: "t", target: "c" },
      { source: "c", target: "task", sourceHandle: "true" },
      { source: "task", target: "pl" },
      { source: "c", target: "note", sourceHandle: "false" },
    ],
  };

  it("validates graphs, runs branches against a lead, logs the run", async () => {
    const { a, wsA } = await two();
    expect((await post(base(wsA, "workflows"), { name: "bad", graph: { nodes: [{ id: "x", type: "explode", data: {} }], edges: [] } }, { cookie: a.cookie })).status).toBe(400);
    const wf = (await post(base(wsA, "workflows"), { name: "Route", graph }, { cookie: a.cookie })).body;
    const inCity = (await post(base(wsA, "leads"), { name: "In", city: "Bhopal" }, { cookie: a.cookie })).body;
    const out = (await post(base(wsA, "leads"), { name: "Out", city: "Delhi" }, { cookie: a.cookie })).body;
    const r1 = await post(base(wsA, `workflows/${wf.id}/run`), { lead_id: inCity.id }, { cookie: a.cookie });
    expect(r1.body.status).toBe("succeeded");
    expect((await get(base(wsA, `leads/${inCity.id}`), { cookie: a.cookie })).body.pipeline).toBe("contacted");
    const tasks = await get(base(wsA, "tasks"), { cookie: a.cookie });
    expect(tasks.body.tasks.map((t: any) => t.title)).toContain("Call them");
    const r2 = await post(base(wsA, `workflows/${wf.id}/run`), { lead_id: out.id }, { cookie: a.cookie });
    expect(r2.body.log.map((l: any) => l.node)).toEqual(["t", "c", "note"]);
    expect((await get(base(wsA, `leads/${out.id}`), { cookie: a.cookie })).body.pipeline).toBe("new");
    expect((await get(base(wsA, `workflows/${wf.id}/runs`), { cookie: a.cookie })).body.items).toHaveLength(2);
  });

  it("fires active lead_created workflows on new leads, and won't run on another workspace's lead", async () => {
    const { a, b, wsA, wsB } = await two();
    const wf = (await post(base(wsA, "workflows"), { name: "Auto", status: "active", trigger_kind: "lead_created", graph: { nodes: [{ id: "t", type: "trigger", data: {} }, { id: "n", type: "add_note", data: { note: "auto" } }], edges: [{ source: "t", target: "n" }] } }, { cookie: a.cookie })).body;
    const lead = (await post(base(wsA, "leads"), { name: "New one" }, { cookie: a.cookie })).body;
    expect((await get(base(wsA, `workflows/${wf.id}/runs`), { cookie: a.cookie })).body.items).toHaveLength(1);
    const wfB = (await post(base(wsB, "workflows"), { name: "B", graph }, { cookie: b.cookie })).body;
    expect((await post(base(wsB, `workflows/${wfB.id}/run`), { lead_id: lead.id }, { cookie: b.cookie })).status).toBe(404);
  });

  it("AI builder returns a validated graph and rejects garbage", async () => {
    const { a, wsA } = await two();
    await put(base(wsA, "ai/keys/openai"), { key: "sk-openai-1234567890" }, { cookie: a.cookie });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ choices: [{ message: { content: "```json\n" + JSON.stringify({ nodes: [{ id: "t", type: "trigger", data: {} }], edges: [] }) + "\n```" } }] }), { status: 200 }));
    const ok = await post(base(wsA, "workflows/generate"), { description: "do something" }, { cookie: a.cookie });
    expect(ok.status).toBe(200);
    expect(ok.body.graph.nodes).toHaveLength(1);
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ choices: [{ message: { content: "sorry I can't" } }] }), { status: 200 }));
    expect((await post(base(wsA, "workflows/generate"), { description: "x" }, { cookie: a.cookie })).status).toBe(422);
  });
});

describe("analytics, settings, team, account", () => {
  it("analytics reports real counts only", async () => {
    const { a, wsA } = await two();
    const empty = await get(base(wsA, "analytics"), { cookie: a.cookie });
    expect(empty.body.totals.leads).toBe(0);
    expect(empty.body.pipeline).toEqual([]);
    const l = (await post(base(wsA, "leads"), { name: "W", niche: "Bakery", city: "Bhopal", deal_value: 5000 }, { cookie: a.cookie })).body;
    await put(base(wsA, `leads/${l.id}`), { pipeline: "won" }, { cookie: a.cookie });
    const r = await get(base(wsA, "analytics"), { cookie: a.cookie });
    expect(r.body.totals).toMatchObject({ leads: 1, won: 1, won_value: 5000 });
    expect(r.body.top_niches[0]).toMatchObject({ niche: "Bakery", count: 1, won: 1 });
  });

  it("brand + notifications validate; team add/role/remove enforce roles", async () => {
    const { a, b, wsA } = await two();
    expect((await put(base(wsA, "settings/brand"), { primary_color: "red" }, { cookie: a.cookie })).status).toBe(400);
    expect((await put(base(wsA, "settings/brand"), { primary_color: "#112233", tone: "Friendly" }, { cookie: a.cookie })).body.brand).toMatchObject({ tone: "Friendly" });
    expect((await put(base(wsA, "settings/notifications"), { weekly_digest: "yes" }, { cookie: a.cookie })).status).toBe(400);
    expect((await put(base(wsA, "settings/notifications"), { weekly_digest: true }, { cookie: a.cookie })).status).toBe(200);
    expect((await post(base(wsA, "settings/team"), { email: "ghost@example.com" }, { cookie: a.cookie })).status).toBe(404);
    expect((await post(base(wsA, "settings/team"), { email: "b@example.com", role: "member" }, { cookie: b.cookie })).status).toBe(403);
    expect((await post(base(wsA, "settings/team"), { email: "b@example.com", role: "member" }, { cookie: a.cookie })).status).toBe(201);
    expect((await get(base(wsA, "settings"), { cookie: b.cookie })).status).toBe(200);
    expect((await put(base(wsA, "settings/brand"), { tone: "x" }, { cookie: b.cookie })).status).toBe(403);
    expect((await del(base(wsA, `settings/team/${a.body.user.id}`), { cookie: b.cookie })).status).toBe(403);
    expect((await del(base(wsA, `settings/team/${a.body.user.id}`), { cookie: a.cookie })).status).toBe(404); // owner can't be removed
    expect((await del(base(wsA, `settings/team/${b.body.user.id}`), { cookie: b.cookie })).status).toBe(200); // may leave
  });

  it("account name + change-password", async () => {
    const { a } = await two();
    const n = await put("/api/auth/account", { name: "New Name" }, { cookie: a.cookie });
    expect(n.body.user.name).toBe("New Name");
    expect((await post("/api/auth/change-password", { currentPassword: "wrong", newPassword: "another good pass" }, { cookie: a.cookie })).status).toBe(400);
    const ok = await post("/api/auth/change-password", { currentPassword: "correct horse battery staple", newPassword: "another good pass" }, { cookie: a.cookie });
    expect(ok.status).toBe(200);
    expect((await post("/api/auth/login", { email: "a@example.com", password: "another good pass" })).status).toBe(200);
    expect((await post("/api/auth/login", { email: "a@example.com", password: "correct horse battery staple" })).status).toBe(401);
    expect((await get("/api/auth/me", { cookie: a.cookie })).status).toBe(401); // old session gone (a new cookie was issued)
  });
});

describe("admin overview/users", () => {
  it("is admin-only; role changes are super-admin only", async () => {
    const { a } = await two();
    expect((await get("/api/admin/overview", { cookie: a.cookie })).status).toBe(403);
    const adm = await signupAndGetCookie("adm@example.com");
    await makeAdmin(adm.body.user.id, "admin");
    const ov = await get("/api/admin/overview", { cookie: adm.cookie });
    expect(ov.body).toMatchObject({ users: 3, workspaces: 3 });
    const users = await get("/api/admin/users?q=b@", { cookie: adm.cookie });
    expect(users.body.users.map((u: any) => u.email)).toEqual(["b@example.com"]);
    expect(users.text).not.toContain("password_hash");
    expect((await put(`/api/admin/users/${a.body.user.id}/role`, { role: "admin" }, { cookie: adm.cookie })).status).toBe(403);
    const sup = await signupAndGetCookie("sup@example.com");
    await makeAdmin(sup.body.user.id, "super_admin");
    expect((await put(`/api/admin/users/${a.body.user.id}/role`, { role: "admin" }, { cookie: sup.cookie })).status).toBe(200);
    expect((await put(`/api/admin/users/${sup.body.user.id}/role`, { role: "user" }, { cookie: sup.cookie })).status).toBe(400);
  });
});

describe("Razorpay billing", () => {
  async function hmac(secret: string, msg: string) {
    const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    return Array.from(new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(msg))), (x) => x.toString(16).padStart(2, "0")).join("");
  }
  async function planSetup() {
    const { a, wsA } = await two();
    const adm = await signupAndGetCookie("adm@example.com");
    await makeAdmin(adm.body.user.id);
    const plan = (await post("/api/admin/plans", { name: "Pro" }, { cookie: adm.cookie })).body;
    return { a, wsA, adm, plan };
  }

  it("refuses checkout for unmapped plans, creates a subscription without activating, and only a signed webhook activates", async () => {
    const { a, wsA, adm, plan } = await planSetup();
    expect((await post(base(wsA, "billing/checkout"), { plan_id: plan.id }, { cookie: a.cookie })).status).toBe(409); // not configured by admin
    expect((await put(`/api/admin/plans/${plan.id}`, { razorpay_plan_id: "bad id" }, { cookie: adm.cookie })).status).toBe(400);
    expect((await put(`/api/admin/plans/${plan.id}`, { razorpay_plan_id: "plan_ABC12345xyz", billing_cycles: 12 }, { cookie: adm.cookie })).body.razorpay_plan_id).toBe("plan_ABC12345xyz");
    expect((await get("/api/plans")).body.plans[0].checkout_ready).toBe(true);

    let call1: any = null;
    vi.stubGlobal("fetch", async (url: string, init: any) => {
      call1 = { url, body: JSON.parse(init.body), auth: init.headers.authorization };
      return new Response(JSON.stringify({ id: "sub_TEST123", short_url: "https://rzp.io/x" }), { status: 200 });
    });
    const co = await post(base(wsA, "billing/checkout"), { plan_id: plan.id }, { cookie: a.cookie });
    expect(co.status).toBe(200);
    expect(co.body.subscription_id).toBe("sub_TEST123");
    expect(call1.body).toMatchObject({ plan_id: "plan_ABC12345xyz", total_count: 12 });
    const me = await get("/api/auth/me", { cookie: a.cookie });
    expect(me.body.workspaces[0].subscribed).toBe(false); // creating a checkout never activates

    const body = JSON.stringify({ event: "subscription.activated", payload: { subscription: { entity: { id: "sub_TEST123", current_end: 1900000000 } } } });
    const hook = (sig: string, id: string, b = body) => call("/api/webhooks/razorpay", { method: "POST", body: b, headers: { "x-razorpay-signature": sig, "x-razorpay-event-id": id } });
    expect((await hook("deadbeef", "evt1")).status).toBe(400);
    expect((await get("/api/auth/me", { cookie: a.cookie })).body.workspaces[0].subscribed).toBe(false);
    const good = await hmac("dummy_webhook_secret", body);
    expect((await hook(good, "evt1")).status).toBe(200);
    expect((await get("/api/auth/me", { cookie: a.cookie })).body.workspaces[0]).toMatchObject({ subscribed: true, subscription: { status: "active", planId: plan.id } });
    expect((await hook(good, "evt1")).body.duplicate).toBe(true);

    // client-supplied "notes" can't redirect activation to another subscription
    const other = JSON.stringify({ event: "subscription.cancelled", payload: { subscription: { entity: { id: "sub_UNKNOWN", notes: { workspace_id: wsA } } } } });
    await hook(await hmac("dummy_webhook_secret", other), "evt2", other);
    expect((await get("/api/auth/me", { cookie: a.cookie })).body.workspaces[0].subscribed).toBe(true);
    const cancel = JSON.stringify({ event: "subscription.cancelled", payload: { subscription: { entity: { id: "sub_TEST123" } } } });
    await hook(await hmac("dummy_webhook_secret", cancel), "evt3", cancel);
    expect((await get("/api/auth/me", { cookie: a.cookie })).body.workspaces[0].subscribed).toBe(false);
  });

  it("checkout callback signature is verified but never activates; members can't start checkout", async () => {
    const { a, wsA, adm, plan } = await planSetup();
    await put(`/api/admin/plans/${plan.id}`, { razorpay_plan_id: "plan_ABC12345xyz", billing_cycles: 6 }, { cookie: adm.cookie });
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify({ id: "sub_X1" }), { status: 200 }));
    await post(base(wsA, "billing/checkout"), { plan_id: plan.id }, { cookie: a.cookie });
    const sig = await hmac("dummy_key_secret", "pay_1|sub_X1");
    const ok = await post(base(wsA, "billing/confirm"), { payment_id: "pay_1", subscription_id: "sub_X1", signature: sig }, { cookie: a.cookie });
    expect(ok.body).toMatchObject({ verified: true, activated: false });
    expect((await post(base(wsA, "billing/confirm"), { payment_id: "pay_1", subscription_id: "sub_X1", signature: "bad" }, { cookie: a.cookie })).status).toBe(400);
    const m = await signupAndGetCookie("m@example.com");
    await E.DB.prepare(`INSERT INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?1, ?2, 'member', ?3)`).bind(wsA, m.body.user.id, new Date().toISOString()).run();
    expect((await post(base(wsA, "billing/checkout"), { plan_id: plan.id }, { cookie: m.cookie })).status).toBe(403);
  });

  it("webhook rejects everything when no webhook secret is configured", async () => {
    const saved = E.RAZORPAY_WEBHOOK_SECRET;
    E.RAZORPAY_WEBHOOK_SECRET = "";
    const r = await call("/api/webhooks/razorpay", { method: "POST", body: "{}", headers: { "x-razorpay-signature": "anything" } });
    E.RAZORPAY_WEBHOOK_SECRET = saved;
    expect(r.status).toBe(400);
  });
});
