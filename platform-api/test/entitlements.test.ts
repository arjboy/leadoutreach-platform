import { beforeEach, describe, expect, it } from "vitest";
import {
  checkAndRecordUsage,
  currentPeriodStart,
  recordUsage,
  resolveEntitlements,
  usageSince,
} from "../src/entitlements";
import type { Env } from "../src/types";
import { E, resetDb, signupAndGetCookie } from "./helpers";

const env = E as unknown as Env;

beforeEach(async () => {
  await resetDb();
});

async function newWorkspace(email: string): Promise<string> {
  const { body } = await signupAndGetCookie(email);
  return body.workspace.id as string;
}

async function insertFeature(key: string) {
  await E.DB.prepare(`INSERT INTO features (key, title, description, active, created_at) VALUES (?1, ?2, '', 1, ?3)`)
    .bind(key, key, new Date().toISOString())
    .run();
}

async function insertMetric(key: string, resetPeriod: "day" | "month" | "never" = "month") {
  await E.DB.prepare(
    `INSERT INTO usage_metrics (key, title, unit, reset_period, active, created_at) VALUES (?1, ?2, '', ?3, 1, ?4)`,
  )
    .bind(key, key, resetPeriod, new Date().toISOString())
    .run();
}

async function insertPlan(id: string) {
  const now = new Date().toISOString();
  await E.DB.prepare(
    `INSERT INTO plans (id, name, description, price_display, billing_period, trial_days, visible, active, created_at, updated_at)
     VALUES (?1, ?1, '', NULL, 'month', 0, 1, 1, ?2, ?2)`,
  )
    .bind(id, now)
    .run();
}

async function grantPlanFeature(planId: string, featureKey: string, enabled: boolean) {
  await E.DB.prepare(`INSERT INTO plan_features (plan_id, feature_key, enabled) VALUES (?1, ?2, ?3)`)
    .bind(planId, featureKey, enabled ? 1 : 0)
    .run();
}

async function grantPlanLimit(planId: string, metricKey: string, limit: number | null) {
  await E.DB.prepare(`INSERT INTO plan_limits (plan_id, metric_key, limit_value) VALUES (?1, ?2, ?3)`)
    .bind(planId, metricKey, limit)
    .run();
}

async function setSubscription(workspaceId: string, planId: string | null, status: string) {
  const now = new Date().toISOString();
  await E.DB.prepare(
    `INSERT INTO workspace_subscriptions (workspace_id, plan_id, status, trial_ends_at, current_period_end, created_at, updated_at)
     VALUES (?1, ?2, ?3, NULL, NULL, ?4, ?4)`,
  )
    .bind(workspaceId, planId, status, now)
    .run();
}

async function overrideFeature(workspaceId: string, featureKey: string, enabled: boolean) {
  await E.DB.prepare(
    `INSERT INTO workspace_feature_overrides (workspace_id, feature_key, enabled, note, created_at) VALUES (?1, ?2, ?3, '', ?4)`,
  )
    .bind(workspaceId, featureKey, enabled ? 1 : 0, new Date().toISOString())
    .run();
}

async function overrideLimit(workspaceId: string, metricKey: string, limit: number | null) {
  await E.DB.prepare(
    `INSERT INTO workspace_limit_overrides (workspace_id, metric_key, limit_value, note, created_at) VALUES (?1, ?2, ?3, '', ?4)`,
  )
    .bind(workspaceId, metricKey, limit, new Date().toISOString())
    .run();
}

describe("resolveEntitlements", () => {
  it("grants nothing to a brand-new workspace with no plan and no overrides -- absent, not unlimited", async () => {
    const ws = await newWorkspace("fresh@example.com");
    const ent = await resolveEntitlements(env, ws);
    expect(ent.features).toEqual({});
    expect(ent.limits).toEqual({});
  });

  it("grants what the active plan grants", async () => {
    const ws = await newWorkspace("planned@example.com");
    await insertFeature("crm");
    await insertMetric("leads");
    await insertPlan("plan_aaaaaaaaaaaaaaaaaaaaaaaa");
    await grantPlanFeature("plan_aaaaaaaaaaaaaaaaaaaaaaaa", "crm", true);
    await grantPlanLimit("plan_aaaaaaaaaaaaaaaaaaaaaaaa", "leads", 100);
    await setSubscription(ws, "plan_aaaaaaaaaaaaaaaaaaaaaaaa", "active");

    const ent = await resolveEntitlements(env, ws);
    expect(ent.features).toEqual({ crm: true });
    expect(ent.limits).toEqual({ leads: 100 });
  });

  it("a trial subscription also grants the plan", async () => {
    const ws = await newWorkspace("trial@example.com");
    await insertFeature("crm");
    await insertPlan("plan_bbbbbbbbbbbbbbbbbbbbbbbb");
    await grantPlanFeature("plan_bbbbbbbbbbbbbbbbbbbbbbbb", "crm", true);
    await setSubscription(ws, "plan_bbbbbbbbbbbbbbbbbbbbbbbb", "trial");

    const ent = await resolveEntitlements(env, ws);
    expect(ent.features).toEqual({ crm: true });
  });

  it.each(["past_due", "cancelled", "expired", "none"])(
    "a %s subscription grants nothing from the plan",
    async (status) => {
      const ws = await newWorkspace(`${status}@example.com`);
      await insertFeature("crm");
      await insertMetric("leads");
      await insertPlan(`plan_${status.padEnd(20, "0")}`);
      await grantPlanFeature(`plan_${status.padEnd(20, "0")}`, "crm", true);
      await grantPlanLimit(`plan_${status.padEnd(20, "0")}`, "leads", 50);
      await setSubscription(ws, `plan_${status.padEnd(20, "0")}`, status);

      const ent = await resolveEntitlements(env, ws);
      expect(ent.features).toEqual({});
      expect(ent.limits).toEqual({});
    },
  );

  it("a workspace override wins over the plan's grant", async () => {
    const ws = await newWorkspace("override@example.com");
    await insertFeature("crm");
    await insertMetric("leads");
    await insertPlan("plan_cccccccccccccccccccccccc");
    await grantPlanFeature("plan_cccccccccccccccccccccccc", "crm", true);
    await grantPlanLimit("plan_cccccccccccccccccccccccc", "leads", 100);
    await setSubscription(ws, "plan_cccccccccccccccccccccccc", "active");

    // Override flips the feature off and lowers the limit.
    await overrideFeature(ws, "crm", false);
    await overrideLimit(ws, "leads", 10);

    const ent = await resolveEntitlements(env, ws);
    expect(ent.features).toEqual({ crm: false });
    expect(ent.limits).toEqual({ leads: 10 });
  });

  it("an override can grant unlimited (null) even when the plan set a finite limit", async () => {
    const ws = await newWorkspace("unlimited-override@example.com");
    await insertMetric("leads");
    await insertPlan("plan_dddddddddddddddddddddddd");
    await grantPlanLimit("plan_dddddddddddddddddddddddd", "leads", 5);
    await setSubscription(ws, "plan_dddddddddddddddddddddddd", "active");
    await overrideLimit(ws, "leads", null);

    const ent = await resolveEntitlements(env, ws);
    expect(ent.limits.leads).toBeNull();
  });

  it("an override works for a workspace with no active plan (support/testing access)", async () => {
    const ws = await newWorkspace("support-override@example.com");
    await insertFeature("crm");
    await overrideFeature(ws, "crm", true);

    const ent = await resolveEntitlements(env, ws);
    expect(ent.features).toEqual({ crm: true });
  });
});

describe("currentPeriodStart", () => {
  it("day resets to start of UTC day", () => {
    const now = new Date("2026-03-15T14:22:07.000Z");
    expect(currentPeriodStart({ reset_period: "day" }, now)).toBe("2026-03-15T00:00:00.000Z");
  });

  it("month resets to the 1st of the UTC month", () => {
    const now = new Date("2026-03-15T14:22:07.000Z");
    expect(currentPeriodStart({ reset_period: "month" }, now)).toBe("2026-03-01T00:00:00.000Z");
  });

  it("never has no reset -- returns null", () => {
    const now = new Date("2026-03-15T14:22:07.000Z");
    expect(currentPeriodStart({ reset_period: "never" }, now)).toBeNull();
  });
});

describe("usageSince", () => {
  it("only sums events at/after the given period start", async () => {
    const ws = await newWorkspace("usage-since@example.com");
    const insertEvent = `INSERT INTO usage_events (workspace_id, metric_key, amount, ts) VALUES (?1, ?2, ?3, ?4)`;
    await E.DB.batch([
      E.DB.prepare(insertEvent).bind(ws, "leads", 5, "2026-03-01T00:00:00.000Z"),
      E.DB.prepare(insertEvent).bind(ws, "leads", 7, "2026-03-15T00:00:00.000Z"),
      E.DB.prepare(insertEvent).bind(ws, "leads", 3, "2026-02-28T23:59:59.000Z"),
    ]);
    const total = await usageSince(env, ws, "leads", "2026-03-01T00:00:00.000Z");
    expect(total).toBe(12); // 5 + 7, not the Feb 28 event
  });

  it("returns 0 when there are no matching events", async () => {
    const ws = await newWorkspace("usage-since-empty@example.com");
    const total = await usageSince(env, ws, "leads", "2026-01-01T00:00:00.000Z");
    expect(total).toBe(0);
  });
});

describe("checkAndRecordUsage", () => {
  it("blocks and records nothing when the metric isn't entitled at all", async () => {
    const ws = await newWorkspace("not-entitled@example.com");
    await insertMetric("leads");
    const result = await checkAndRecordUsage(env, ws, "leads");
    expect(result).toEqual({ ok: false, reason: "not_entitled" });
    const total = await usageSince(env, ws, "leads", "1970-01-01T00:00:00.000Z");
    expect(total).toBe(0);
  });

  it("blocks and records nothing when the limit is already reached", async () => {
    const ws = await newWorkspace("at-limit@example.com");
    await insertMetric("leads", "month");
    await insertPlan("plan_eeeeeeeeeeeeeeeeeeeeeeee");
    await grantPlanLimit("plan_eeeeeeeeeeeeeeeeeeeeeeee", "leads", 2);
    await setSubscription(ws, "plan_eeeeeeeeeeeeeeeeeeeeeeee", "active");

    expect((await checkAndRecordUsage(env, ws, "leads")).ok).toBe(true);
    expect((await checkAndRecordUsage(env, ws, "leads")).ok).toBe(true);
    const third = await checkAndRecordUsage(env, ws, "leads");
    expect(third).toEqual({ ok: false, reason: "limit_reached" });

    const total = await usageSince(env, ws, "leads", "1970-01-01T00:00:00.000Z");
    expect(total).toBe(2); // the blocked 3rd call never got recorded
  });

  it("allows and records when unlimited (limit === null)", async () => {
    const ws = await newWorkspace("unlimited@example.com");
    await insertMetric("ai_requests", "month");
    await insertPlan("plan_ffffffffffffffffffffffff");
    await grantPlanLimit("plan_ffffffffffffffffffffffff", "ai_requests", null);
    await setSubscription(ws, "plan_ffffffffffffffffffffffff", "active");

    for (let i = 0; i < 5; i++) {
      const r = await checkAndRecordUsage(env, ws, "ai_requests");
      expect(r.ok).toBe(true);
    }
    const total = await usageSince(env, ws, "ai_requests", "1970-01-01T00:00:00.000Z");
    expect(total).toBe(5);
  });

  it("allows and records when comfortably under the limit", async () => {
    const ws = await newWorkspace("under-limit@example.com");
    await insertMetric("emails", "month");
    await insertPlan("plan_1111111111111111111111a1");
    await grantPlanLimit("plan_1111111111111111111111a1", "emails", 1000);
    await setSubscription(ws, "plan_1111111111111111111111a1", "active");

    const r = await checkAndRecordUsage(env, ws, "emails", 10);
    expect(r).toEqual({ ok: true });
    const total = await usageSince(env, ws, "emails", "1970-01-01T00:00:00.000Z");
    expect(total).toBe(10);
  });

  it("respects an override limit that is stricter than the plan's", async () => {
    const ws = await newWorkspace("override-limit@example.com");
    await insertMetric("leads", "month");
    await insertPlan("plan_22222222222222222222bb22");
    await grantPlanLimit("plan_22222222222222222222bb22", "leads", 1000);
    await setSubscription(ws, "plan_22222222222222222222bb22", "active");
    await overrideLimit(ws, "leads", 1);

    expect((await checkAndRecordUsage(env, ws, "leads")).ok).toBe(true);
    const second = await checkAndRecordUsage(env, ws, "leads");
    expect(second).toEqual({ ok: false, reason: "limit_reached" });
  });
});

// recordUsage itself, unconditionally.
describe("recordUsage", () => {
  it("inserts a usage_events row with the given amount, defaulting to 1", async () => {
    const ws = await newWorkspace("record-usage@example.com");
    await recordUsage(env, ws, "leads");
    await recordUsage(env, ws, "leads", 4);
    const total = await usageSince(env, ws, "leads", "1970-01-01T00:00:00.000Z");
    expect(total).toBe(5);
  });
});
