import { beforeEach, describe, expect, it } from "vitest";
import { E, call, get, makeAdmin, post, resetDb, signupAndGetCookie } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

const put = (path: string, data: unknown, extra: any = {}) => call(path, { method: "PUT", body: JSON.stringify(data), ...extra });

describe("onboarding", () => {
  it("/me reports onboarding incomplete + unsubscribed for a fresh signup", async () => {
    const { cookie } = await signupAndGetCookie("new@example.com");
    const me = await get("/api/auth/me", { cookie });
    expect(me.body.user.role).toBe("user");
    expect(me.body.workspaces[0]).toMatchObject({
      role: "owner",
      onboardingCompleted: false,
      subscribed: false,
      subscription: { status: "none", planId: null },
    });
  });

  it("saves partial progress, then completes and renames the workspace", async () => {
    const { cookie, body } = await signupAndGetCookie("owner@example.com");
    const ws = body.workspace.id;

    const partial = await put(`/api/workspaces/${ws}/onboarding`, { business_name: "Acme Dental", industry: "Healthcare" }, { cookie });
    expect(partial.status).toBe(200);
    expect(partial.body).toMatchObject({ business_name: "Acme Dental", completed: false });

    const noGoals = await put(`/api/workspaces/${ws}/onboarding`, { complete: true }, { cookie });
    expect(noGoals.status).toBe(400);

    const done = await put(
      `/api/workspaces/${ws}/onboarding`,
      { location: "Bhopal", offering: "Dental care", goals: ["leads", "bookings"], complete: true },
      { cookie },
    );
    expect(done.status).toBe(200);
    expect(done.body).toMatchObject({ business_name: "Acme Dental", location: "Bhopal", goals: ["leads", "bookings"], completed: true });

    const me = await get("/api/auth/me", { cookie });
    expect(me.body.workspaces[0]).toMatchObject({ name: "Acme Dental", onboardingCompleted: true });
  });

  it("requires a business name to complete, and rejects unknown goals", async () => {
    const { cookie, body } = await signupAndGetCookie("v@example.com");
    const ws = body.workspace.id;
    const r1 = await put(`/api/workspaces/${ws}/onboarding`, { goals: ["leads"], complete: true }, { cookie });
    expect(r1.status).toBe(400);
    const r2 = await put(`/api/workspaces/${ws}/onboarding`, { goals: ["world_domination"] }, { cookie });
    expect(r2.status).toBe(400);
  });

  it("enforces tenant isolation and auth", async () => {
    const a = await signupAndGetCookie("a@example.com");
    const b = await signupAndGetCookie("b@example.com");
    const wsA = a.body.workspace.id;

    expect((await get(`/api/workspaces/${wsA}/onboarding`)).status).toBe(401);
    expect((await get(`/api/workspaces/${wsA}/onboarding`, { cookie: b.cookie })).status).toBe(403);
    expect((await put(`/api/workspaces/${wsA}/onboarding`, { business_name: "Hax" }, { cookie: b.cookie })).status).toBe(403);
    const mine = await get(`/api/workspaces/${wsA}/onboarding`, { cookie: a.cookie });
    expect(mine.status).toBe(200);
    expect(mine.body.business_name).toBe("");
  });

  it("does not let a plain member edit the profile", async () => {
    const a = await signupAndGetCookie("own@example.com");
    const m = await signupAndGetCookie("mem@example.com");
    await E.DB.prepare(`INSERT INTO workspace_members (workspace_id, user_id, role, created_at) VALUES (?1, ?2, 'member', ?3)`)
      .bind(a.body.workspace.id, m.body.user.id, new Date().toISOString())
      .run();
    const r = await put(`/api/workspaces/${a.body.workspace.id}/onboarding`, { business_name: "x" }, { cookie: m.cookie });
    expect(r.status).toBe(403);
    expect((await get(`/api/workspaces/${a.body.workspace.id}/onboarding`, { cookie: m.cookie })).status).toBe(200);
  });
});

describe("GET /api/plans (public)", () => {
  it("returns an empty list when the admin has configured nothing", async () => {
    const r = await get("/api/plans");
    expect(r.status).toBe(200);
    expect(r.body).toEqual({ plans: [] });
  });

  it("exposes only visible+active plans with admin-configured features and limits, no auth required", async () => {
    const { cookie, body } = await signupAndGetCookie("adm@example.com");
    await makeAdmin(body.user.id);
    await post("/api/admin/features", { key: "crm", title: "CRM" }, { cookie });
    await post("/api/admin/features", { key: "hidden_feat", title: "Off" }, { cookie });
    await post("/api/admin/usage-metrics", { key: "leads", title: "Leads", unit: "leads", reset_period: "month" }, { cookie });

    const mk = async (data: any) => (await post("/api/admin/plans", data, { cookie })).body;
    const shown = await mk({ name: "Shown", price_display: "whatever the admin typed" });
    const hidden = await mk({ name: "Hidden", visible: false });
    const inactive = await mk({ name: "Inactive", active: false });
    const noPrice = await mk({ name: "NoPrice" });
    const planId = (p: any) => p.id ?? p.plan?.id;

    await put(`/api/admin/plans/${planId(shown)}/features/crm`, { enabled: true }, { cookie });
    await put(`/api/admin/plans/${planId(shown)}/features/hidden_feat`, { enabled: false }, { cookie });
    await put(`/api/admin/plans/${planId(shown)}/limits/leads`, { limit: null }, { cookie });
    await put(`/api/admin/plans/${planId(noPrice)}/limits/leads`, { limit: 0 }, { cookie });

    const r = await get("/api/plans"); // no cookie
    expect(r.status).toBe(200);
    const names = r.body.plans.map((p: any) => p.name);
    expect(names).toContain("Shown");
    expect(names).toContain("NoPrice");
    expect(names).not.toContain("Hidden");
    expect(names).not.toContain("Inactive");
    const s = r.body.plans.find((p: any) => p.name === "Shown");
    expect(s.price_display).toBe("whatever the admin typed");
    expect(s.features.map((f: any) => f.key)).toEqual(["crm"]);
    expect(s.limits).toEqual([{ key: "leads", title: "Leads", unit: "leads", reset_period: "month", limit_value: null }]);
    const np = r.body.plans.find((p: any) => p.name === "NoPrice");
    expect(np.price_display).toBeNull();
    expect(np.limits[0].limit_value).toBe(0);
    // no admin-only fields leak
    expect(s.visible).toBeUndefined();
    expect(s.created_at).toBeUndefined();
    void hidden; void inactive;
  });
});
