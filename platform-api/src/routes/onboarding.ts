import { Hono } from "hono";
import type { Env } from "../types";
import { json } from "../util";
import { requireWorkspaceMember } from "../workspace";

/** Goal keys are a fixed UI vocabulary (what the user is trying to achieve), not a business/pricing decision. */
export const GOAL_KEYS = ["leads", "sales", "bookings", "brand_awareness", "customer_retention", "other"] as const;

export interface OnboardingProfile {
  business_name: string;
  industry: string;
  location: string;
  offering: string;
  goals: string[];
  completed: boolean;
  completed_at: string | null;
}

const EMPTY: OnboardingProfile = {
  business_name: "",
  industry: "",
  location: "",
  offering: "",
  goals: [],
  completed: false,
  completed_at: null,
};

export async function loadProfile(env: Env, workspaceId: string): Promise<OnboardingProfile> {
  const row = await env.DB.prepare(
    `SELECT business_name, industry, location, offering, goals, onboarding_completed_at
     FROM workspace_profiles WHERE workspace_id = ?1`,
  )
    .bind(workspaceId)
    .first<{
      business_name: string;
      industry: string;
      location: string;
      offering: string;
      goals: string;
      onboarding_completed_at: string | null;
    }>();
  if (!row) return { ...EMPTY };
  let goals: string[] = [];
  try {
    const parsed = JSON.parse(row.goals);
    if (Array.isArray(parsed)) goals = parsed.filter((g) => typeof g === "string");
  } catch {
    // corrupt JSON -> treat as no goals
  }
  return {
    business_name: row.business_name,
    industry: row.industry,
    location: row.location,
    offering: row.offering,
    goals,
    completed: !!row.onboarding_completed_at,
    completed_at: row.onboarding_completed_at,
  };
}

const onboarding = new Hono<{ Bindings: Env }>();

// GET /api/workspaces/:workspaceId/onboarding
onboarding.get("/", async (c) => {
  const ctx = await requireWorkspaceMember(c.env, c.req.raw, c.req.param("workspaceId") ?? "");
  if (ctx instanceof Response) return ctx;
  return json(await loadProfile(c.env, c.req.param("workspaceId") ?? ""));
});

function str(v: unknown, max: number): string | null {
  if (v === undefined) return null;
  if (typeof v !== "string") return null;
  return v.trim().slice(0, max);
}

// PUT /api/workspaces/:workspaceId/onboarding
// Partial save of profile fields; { complete: true } additionally requires business_name and stamps
// onboarding_completed_at. Only owners/admins may change the workspace profile.
onboarding.put("/", async (c) => {
  const env = c.env;
  const workspaceId = c.req.param("workspaceId") ?? "";
  const ctx = await requireWorkspaceMember(env, c.req.raw, workspaceId);
  if (ctx instanceof Response) return ctx;
  if (ctx.role === "member") return json({ error: "Only workspace owners and admins can edit the profile" }, 403);

  let body: Record<string, unknown>;
  try {
    const b = await c.req.json();
    body = b && typeof b === "object" ? (b as Record<string, unknown>) : {};
  } catch {
    return json({ error: "Invalid request body" }, 400);
  }

  const current = await loadProfile(env, workspaceId);
  for (const k of ["business_name", "industry", "location", "offering"] as const) {
    if (k in body && typeof body[k] !== "string") return json({ error: `${k} must be a string` }, 400);
  }
  let goals = current.goals;
  if ("goals" in body) {
    if (!Array.isArray(body.goals) || body.goals.some((g) => typeof g !== "string")) {
      return json({ error: "goals must be an array of strings" }, 400);
    }
    const bad = (body.goals as string[]).find((g) => !(GOAL_KEYS as readonly string[]).includes(g));
    if (bad) return json({ error: `Unknown goal: ${bad}` }, 400);
    goals = Array.from(new Set(body.goals as string[]));
  }
  const next = {
    business_name: str(body.business_name, 160) ?? current.business_name,
    industry: str(body.industry, 120) ?? current.industry,
    location: str(body.location, 160) ?? current.location,
    offering: str(body.offering, 1000) ?? current.offering,
    goals,
  };

  const complete = body.complete === true;
  if (complete) {
    if (!next.business_name) return json({ error: "business_name is required to finish onboarding" }, 400);
    if (next.goals.length === 0) return json({ error: "Pick at least one goal to finish onboarding" }, 400);
  }

  const now = new Date().toISOString();
  const completedAt = complete ? current.completed_at ?? now : current.completed_at;
  await env.DB.prepare(
    `INSERT INTO workspace_profiles
       (workspace_id, business_name, industry, location, offering, goals, onboarding_completed_at, created_at, updated_at)
     VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?8)
     ON CONFLICT(workspace_id) DO UPDATE SET
       business_name = ?2, industry = ?3, location = ?4, offering = ?5, goals = ?6,
       onboarding_completed_at = ?7, updated_at = ?8`,
  )
    .bind(workspaceId, next.business_name, next.industry, next.location, next.offering, JSON.stringify(next.goals), completedAt, now)
    .run();

  // The workspace's display name follows the business name once the user has given one.
  if (next.business_name) {
    await env.DB.prepare(`UPDATE workspaces SET name = ?2, updated_at = ?3 WHERE id = ?1`)
      .bind(workspaceId, next.business_name, now)
      .run();
  }

  return json(await loadProfile(env, workspaceId));
});

export default onboarding;
