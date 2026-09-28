import { beforeEach, describe, expect, it } from "vitest";
import { call, get, makeAdmin, post, resetDb, signupAndGetCookie } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

async function adminCookie(email: string): Promise<{ cookie: string; userId: string }> {
  const { cookie, body } = await signupAndGetCookie(email);
  await makeAdmin(body.user.id);
  return { cookie, userId: body.user.id };
}

const put = (path: string, data: unknown, extra: any = {}) => call(path, { method: "PUT", body: JSON.stringify(data), ...extra });
const del = (path: string, extra: any = {}) => call(path, { method: "DELETE", ...extra });

async function lastAudit(cookie: string) {
  const r = await get("/api/admin/audit?limit=1", { cookie });
  expect(r.status).toBe(200);
  return r.body.audit[0];
}

// ---------------------------------------------------------------------------------------------- features

describe("admin features CRUD", () => {
  it("creates, lists, updates, and deletes a feature, auditing every mutation", async () => {
    const { cookie, userId } = await adminCookie("feat-admin@example.com");

    const create = await post("/api/admin/features", { key: "crm", title: "CRM", description: "Contacts" }, { cookie });
    expect(create.status).toBe(201);
    expect(create.body).toMatchObject({ key: "crm", title: "CRM", active: true });

    let audit = await lastAudit(cookie);
    expect(audit.action).toBe("feature.create");
    expect(audit.target).toBe("crm");
    expect(audit.actor).toMatchObject({ id: userId, email: "feat-admin@example.com" });
    expect(audit.actor.password_hash).toBeUndefined();

    const list = await get("/api/admin/features", { cookie });
    expect(list.status).toBe(200);
    expect(list.body.features.map((f: any) => f.key)).toContain("crm");

    const update = await put("/api/admin/features/crm", { title: "CRM Suite", active: false }, { cookie });
    expect(update.status).toBe(200);
    expect(update.body).toMatchObject({ title: "CRM Suite", active: false });

    audit = await lastAudit(cookie);
    expect(audit.action).toBe("feature.update");

    const del1 = await del("/api/admin/features/crm", { cookie });
    expect(del1.status).toBe(200);

    audit = await lastAudit(cookie);
    expect(audit.action).toBe("feature.delete");

    const list2 = await get("/api/admin/features", { cookie });
    expect(list2.body.features.map((f: any) => f.key)).not.toContain("crm");

    // Deleting again -> not found.
    const del2 = await del("/api/admin/features/crm", { cookie });
    expect(del2.status).toBe(404);
  });

  it("rejects a bad key format and a duplicate key", async () => {
    const { cookie } = await adminCookie("feat-bad@example.com");
    const bad = await post("/api/admin/features", { key: "Not_Valid", title: "x" }, { cookie });
    expect(bad.status).toBe(400);

    const ok = await post("/api/admin/features", { key: "leads_feature", title: "Leads" }, { cookie });
    expect(ok.status).toBe(201);
    const dup = await post("/api/admin/features", { key: "leads_feature", title: "Leads again" }, { cookie });
    expect(dup.status).toBe(400);
  });

  it("requires a non-empty title", async () => {
    const { cookie } = await adminCookie("feat-notitle@example.com");
    const r = await post("/api/admin/features", { key: "no_title" }, { cookie });
    expect(r.status).toBe(400);
  });
});

// ------------------------------------------------------------------------------------------ usage metrics

describe("admin usage-metrics CRUD", () => {
  it("creates, lists, updates, and deletes a usage metric", async () => {
    const { cookie } = await adminCookie("metric-admin@example.com");

    const create = await post(
      "/api/admin/usage-metrics",
      { key: "leads", title: "Leads", unit: "leads", reset_period: "month" },
      { cookie },
    );
    expect(create.status).toBe(201);

    const update = await put("/api/admin/usage-metrics/leads", { reset_period: "day" }, { cookie });
    expect(update.status).toBe(200);
    expect(update.body.reset_period).toBe("day");

    const del1 = await del("/api/admin/usage-metrics/leads", { cookie });
    expect(del1.status).toBe(200);
    expect((await del("/api/admin/usage-metrics/leads", { cookie })).status).toBe(404);
  });

  it("rejects an invalid reset_period", async () => {
    const { cookie } = await adminCookie("metric-badreset@example.com");
    const r = await post("/api/admin/usage-metrics", { key: "storage_mb", title: "Storage", reset_period: "weekly" }, { cookie });
    expect(r.status).toBe(400);
  });
});

// ------------------------------------------------------------------------------------------------- plans

describe("admin plans CRUD", () => {
  it("creates, reads, updates, and deletes a plan", async () => {
    const { cookie } = await adminCookie("plan-admin@example.com");

    const create = await post(
      "/api/admin/plans",
      { name: "Pro", price_display: "$29/mo", billing_period: "month", trial_days: 14 },
      { cookie },
    );
    expect(create.status).toBe(201);
    const planId = create.body.id as string;
    expect(planId).toMatch(/^plan_[0-9a-f]{24}$/);

    const detail = await get(`/api/admin/plans/${planId}`, { cookie });
    expect(detail.status).toBe(200);
    expect(detail.body.plan.name).toBe("Pro");
    expect(detail.body.features).toEqual({});
    expect(detail.body.limits).toEqual({});

    const update = await put(`/api/admin/plans/${planId}`, { name: "Pro Plus", trial_days: 30 }, { cookie });
    expect(update.status).toBe(200);
    expect(update.body.name).toBe("Pro Plus");
    expect(update.body.trial_days).toBe(30);

    const del1 = await del(`/api/admin/plans/${planId}`, { cookie });
    expect(del1.status).toBe(200);
    expect((await get(`/api/admin/plans/${planId}`, { cookie })).status).toBe(404);
  });

  it("rejects invalid billing_period, negative trial_days, and an oversized price_display", async () => {
    const { cookie } = await adminCookie("plan-invalid@example.com");
    expect((await post("/api/admin/plans", { name: "X", billing_period: "weekly" }, { cookie })).status).toBe(400);
    expect((await post("/api/admin/plans", { name: "X", trial_days: -1 }, { cookie })).status).toBe(400);
    expect((await post("/api/admin/plans", { name: "X", price_display: "$".repeat(81) }, { cookie })).status).toBe(400);
  });

  it("refuses to delete a plan that a workspace is subscribed to", async () => {
    const { cookie } = await adminCookie("plan-inuse@example.com");
    const { body: wsBody } = await signupAndGetCookie("plan-inuse-ws@example.com");
    const workspaceId = wsBody.workspace.id;

    const plan = await post("/api/admin/plans", { name: "Starter" }, { cookie });
    const planId = plan.body.id;

    const sub = await put(`/api/admin/workspaces/${workspaceId}/subscription`, { plan_id: planId, status: "active" }, { cookie });
    expect(sub.status).toBe(200);

    const delAttempt = await del(`/api/admin/plans/${planId}`, { cookie });
    expect(delAttempt.status).toBe(400);
  });
});

// ------------------------------------------------------------------------------------- plan_features/limits

describe("plan feature and limit grants", () => {
  it("grants and revokes a plan feature (revoke = absent, not explicit false)", async () => {
    const { cookie } = await adminCookie("plan-feat@example.com");
    await post("/api/admin/features", { key: "ai_assistant", title: "AI" }, { cookie });
    const plan = await post("/api/admin/plans", { name: "Pro" }, { cookie });
    const planId = plan.body.id;

    const grant = await put(`/api/admin/plans/${planId}/features/ai_assistant`, { enabled: true }, { cookie });
    expect(grant.status).toBe(200);

    let detail = await get(`/api/admin/plans/${planId}`, { cookie });
    expect(detail.body.features).toEqual({ ai_assistant: true });

    const revoke = await del(`/api/admin/plans/${planId}/features/ai_assistant`, { cookie });
    expect(revoke.status).toBe(200);

    detail = await get(`/api/admin/plans/${planId}`, { cookie });
    expect(detail.body.features).toEqual({}); // absent, not { ai_assistant: false }
  });

  it("grants and revokes a plan limit, accepting null for unlimited", async () => {
    const { cookie } = await adminCookie("plan-limit@example.com");
    await post("/api/admin/usage-metrics", { key: "leads", title: "Leads" }, { cookie });
    const plan = await post("/api/admin/plans", { name: "Pro" }, { cookie });
    const planId = plan.body.id;

    const grant = await put(`/api/admin/plans/${planId}/limits/leads`, { limit: 500 }, { cookie });
    expect(grant.status).toBe(200);
    expect((await get(`/api/admin/plans/${planId}`, { cookie })).body.limits).toEqual({ leads: 500 });

    const grantUnlimited = await put(`/api/admin/plans/${planId}/limits/leads`, { limit: null }, { cookie });
    expect(grantUnlimited.status).toBe(200);
    expect((await get(`/api/admin/plans/${planId}`, { cookie })).body.limits).toEqual({ leads: null });

    const revoke = await del(`/api/admin/plans/${planId}/limits/leads`, { cookie });
    expect(revoke.status).toBe(200);
    expect((await get(`/api/admin/plans/${planId}`, { cookie })).body.limits).toEqual({});
  });

  it("404s granting a feature/limit that doesn't exist, or on an unknown plan", async () => {
    const { cookie } = await adminCookie("plan-missing@example.com");
    const plan = await post("/api/admin/plans", { name: "Pro" }, { cookie });
    const planId = plan.body.id;

    const missingFeature = await put(`/api/admin/plans/${planId}/features/nope`, { enabled: true }, { cookie });
    expect(missingFeature.status).toBe(404);

    const missingPlan = await put(`/api/admin/plans/plan_000000000000000000000000/features/nope`, { enabled: true }, { cookie });
    expect(missingPlan.status).toBe(404);
  });
});

// --------------------------------------------------------------------------------------------- workspaces

describe("admin workspaces", () => {
  it("lists workspaces with subscription status, paginated", async () => {
    const { cookie } = await adminCookie("ws-list-admin@example.com");
    await signupAndGetCookie("ws-list-1@example.com");
    await signupAndGetCookie("ws-list-2@example.com");

    const r = await get("/api/admin/workspaces?limit=1&offset=0", { cookie });
    expect(r.status).toBe(200);
    expect(r.body.workspaces).toHaveLength(1);
    expect(r.body.limit).toBe(1);
    expect(typeof r.body.total).toBe("number");
    expect(r.body.total).toBeGreaterThanOrEqual(3); // admin's own workspace + 2 more
  });

  it("assigns a plan/status to a workspace and reflects it in the entitlements debug view", async () => {
    const { cookie } = await adminCookie("ws-sub-admin@example.com");
    const { body: wsBody } = await signupAndGetCookie("ws-sub-target@example.com");
    const workspaceId = wsBody.workspace.id;

    await post("/api/admin/features", { key: "crm", title: "CRM" }, { cookie });
    const plan = await post("/api/admin/plans", { name: "Pro" }, { cookie });
    const planId = plan.body.id;
    await put(`/api/admin/plans/${planId}/features/crm`, { enabled: true }, { cookie });

    const assign = await put(`/api/admin/workspaces/${workspaceId}/subscription`, { plan_id: planId, status: "active" }, { cookie });
    expect(assign.status).toBe(200);

    const ent = await get(`/api/admin/workspaces/${workspaceId}/entitlements`, { cookie });
    expect(ent.status).toBe(200);
    expect(ent.body.entitlements.features).toEqual({ crm: true });
    expect(ent.body.subscription.plan_id).toBe(planId);
    expect(ent.body.subscription.status).toBe("active");
  });

  it("rejects an unknown plan_id and an invalid status on subscription assignment", async () => {
    const { cookie } = await adminCookie("ws-sub-invalid@example.com");
    const { body: wsBody } = await signupAndGetCookie("ws-sub-invalid-target@example.com");
    const workspaceId = wsBody.workspace.id;

    const badPlan = await put(`/api/admin/workspaces/${workspaceId}/subscription`, { plan_id: "plan_ffffffffffffffffffffffff", status: "active" }, { cookie });
    expect(badPlan.status).toBe(400);

    const badStatus = await put(`/api/admin/workspaces/${workspaceId}/subscription`, { plan_id: null, status: "vip" }, { cookie });
    expect(badStatus.status).toBe(400);
  });

  it("404s subscription assignment for an unknown workspace", async () => {
    const { cookie } = await adminCookie("ws-sub-404@example.com");
    const r = await put("/api/admin/workspaces/ws_doesnotexist00000000/subscription", { plan_id: null, status: "none" }, { cookie });
    expect(r.status).toBe(404);
  });

  it("sets and clears a workspace feature override, and a workspace limit override", async () => {
    const { cookie } = await adminCookie("ws-override-admin@example.com");
    const { body: wsBody } = await signupAndGetCookie("ws-override-target@example.com");
    const workspaceId = wsBody.workspace.id;

    await post("/api/admin/features", { key: "crm", title: "CRM" }, { cookie });
    await post("/api/admin/usage-metrics", { key: "leads", title: "Leads" }, { cookie });

    const setFeature = await put(`/api/admin/workspaces/${workspaceId}/overrides/features/crm`, { enabled: true, note: "support grant" }, { cookie });
    expect(setFeature.status).toBe(200);
    const setLimit = await put(`/api/admin/workspaces/${workspaceId}/overrides/limits/leads`, { limit: 3, note: "trial cap" }, { cookie });
    expect(setLimit.status).toBe(200);

    let ent = await get(`/api/admin/workspaces/${workspaceId}/entitlements`, { cookie });
    expect(ent.body.entitlements.features).toEqual({ crm: true });
    expect(ent.body.entitlements.limits).toEqual({ leads: 3 });
    expect(ent.body.feature_overrides).toHaveLength(1);
    expect(ent.body.limit_overrides).toHaveLength(1);

    await del(`/api/admin/workspaces/${workspaceId}/overrides/features/crm`, { cookie });
    await del(`/api/admin/workspaces/${workspaceId}/overrides/limits/leads`, { cookie });

    ent = await get(`/api/admin/workspaces/${workspaceId}/entitlements`, { cookie });
    expect(ent.body.entitlements.features).toEqual({});
    expect(ent.body.entitlements.limits).toEqual({});
  });
});

// -------------------------------------------------------------------------------------------------- audit

describe("admin_audit", () => {
  it("records one row per mutating action, newest first, without leaking password_hash", async () => {
    const { cookie, userId } = await adminCookie("audit-admin@example.com");
    await post("/api/admin/features", { key: "a_feature", title: "A" }, { cookie });
    await post("/api/admin/usage-metrics", { key: "a_metric", title: "A" }, { cookie });
    await post("/api/admin/plans", { name: "A Plan" }, { cookie });

    const r = await get("/api/admin/audit?limit=10", { cookie });
    expect(r.status).toBe(200);
    expect(r.body.audit.length).toBeGreaterThanOrEqual(3);
    const actions = r.body.audit.map((a: any) => a.action);
    expect(actions).toContain("feature.create");
    expect(actions).toContain("usage_metric.create");
    expect(actions).toContain("plan.create");

    for (const entry of r.body.audit) {
      expect(entry.actor.password_hash).toBeUndefined();
      if (entry.actor) {
        expect(Object.keys(entry.actor).sort()).toEqual(["email", "id", "name"].sort());
      }
    }

    // newest first -- ORDER BY ts DESC, id DESC, so ids are non-increasing even when timestamps tie.
    const ids = r.body.audit.map((a: any) => a.id as number);
    for (let i = 1; i < ids.length; i++) {
      expect(ids[i - 1]).toBeGreaterThan(ids[i]);
    }
    expect(r.body.audit[0].actor.id).toBe(userId);
  });
});

// ----------------------------------------------------------------------------------------- method/route sanity

describe("GET vs mutating methods on admin routes", () => {
  it("PUT/DELETE reject an unauthenticated caller the same as GET", async () => {
    expect((await put("/api/admin/features/whatever", { title: "x" })).status).toBe(401);
    expect((await del("/api/admin/features/whatever")).status).toBe(401);
  });
});
