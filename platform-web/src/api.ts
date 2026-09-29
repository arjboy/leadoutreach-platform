// Talks to platform-api (separate Worker). Cookies carry the session, so every request needs
// credentials: "include" -- there is no token to attach manually.
const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8787";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { "content-type": "application/json", ...(init?.headers || {}) },
  });
  if (res.status === 204) return undefined as T;
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    // no body
  }
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    if (body && typeof body === "object" && "error" in body) {
      message = String((body as Record<string, unknown>).error);
    }
    throw new ApiError(res.status, message);
  }
  return body as T;
}

export interface User {
  id: string;
  email: string;
  name: string;
  emailVerified: boolean;
  role: "user" | "admin" | "super_admin";
}
export interface Workspace {
  id: string;
  name: string;
  role: string;
  onboardingCompleted: boolean;
  subscription: { status: string; planId: string | null };
  /** true only for trial/active -- the single signal the app is gated on. */
  subscribed: boolean;
}
export interface MeResponse {
  user: User;
  workspaces: Workspace[];
}

export const PIPELINES = [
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
export type Pipeline = (typeof PIPELINES)[number];

export interface Lead {
  id: string;
  workspace_id: string;
  name: string;
  company: string;
  phone: string;
  phone_norm: string;
  email: string;
  website: string;
  address: string;
  city: string;
  niche: string;
  rating: number | null;
  reviews: number | null;
  source: "manual" | "csv_import";
  pipeline: Pipeline;
  deal_value: number | null;
  notes: string;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface LeadActivity {
  id: number;
  kind: string;
  detail: string;
  actor_user_id: string | null;
  ts: string;
}

export interface LeadTask {
  id: string;
  lead_id: string;
  workspace_id: string;
  title: string;
  due_at: string | null;
  done: number;
  created_by: string | null;
  created_at: string;
}

export interface ListLeadsParams {
  pipeline?: Pipeline;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface ListLeadsResponse {
  leads: Lead[];
  total: number;
}

export interface ListActivityResponse {
  activity: LeadActivity[];
  total: number;
}

export interface ListTasksResponse {
  tasks: LeadTask[];
  total: number;
}

export interface ImportLeadsResponse {
  imported: number;
  skipped: number;
  errors: Array<{ row: number; reason: string }>;
}

export interface LeadInput {
  name: string;
  company?: string;
  phone?: string;
  email?: string;
  website?: string;
  address?: string;
  city?: string;
  niche?: string;
  rating?: number | null;
  reviews?: number | null;
  deal_value?: number | null;
  notes?: string;
}

export interface LeadUpdateInput extends Partial<LeadInput> {
  pipeline?: Pipeline;
}

export interface LeadTaskInput {
  title: string;
  due_at?: string | null;
}

export interface LeadTaskUpdateInput {
  title?: string;
  due_at?: string | null;
  done?: boolean;
}

function qs(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const s = search.toString();
  return s ? `?${s}` : "";
}

export const GOALS: Array<{ key: string; label: string }> = [
  { key: "leads", label: "Find new leads" },
  { key: "sales", label: "Close more sales" },
  { key: "bookings", label: "Get more bookings" },
  { key: "brand_awareness", label: "Grow brand awareness" },
  { key: "customer_retention", label: "Keep customers coming back" },
  { key: "other", label: "Something else" },
];

export interface OnboardingProfile {
  business_name: string;
  industry: string;
  location: string;
  offering: string;
  goals: string[];
  completed: boolean;
  completed_at: string | null;
}

export interface PublicPlan {
  id: string;
  name: string;
  description: string;
  price_display: string | null;
  billing_period: "month" | "year" | "lifetime" | "custom";
  trial_days: number;
  checkout_ready?: boolean;
  features: Array<{ key: string; title: string; description: string }>;
  limits: Array<{ key: string; title: string; unit: string; reset_period: "day" | "month" | "never"; limit_value: number | null }>;
}

// ---- admin ----
export interface AdminFeature { key: string; title: string; description: string; active: number | boolean; created_at: string }
export interface AdminMetric { key: string; title: string; unit: string; reset_period: "day" | "month" | "never"; active: number | boolean; created_at: string }
export interface AdminPlan {
  id: string; name: string; description: string; price_display: string | null;
  billing_period: "month" | "year" | "lifetime" | "custom"; trial_days: number; visible: boolean; active: boolean;
  razorpay_plan_id: string | null; billing_cycles: number | null;
  created_at: string; updated_at: string;
}
export interface AdminPlanDetail { plan: AdminPlan; features: Record<string, boolean>; limits: Record<string, number | null> }
export interface AdminPlanInput {
  name?: string; description?: string; price_display?: string | null; billing_period?: AdminPlan["billing_period"];
  trial_days?: number; visible?: boolean; active?: boolean; razorpay_plan_id?: string | null; billing_cycles?: number | null;
}
export const SUB_STATUSES = ["none", "trial", "active", "past_due", "cancelled", "expired"] as const;
export interface AdminWorkspaceRow { id: string; name: string; owner_user_id: string; created_at: string; plan_id: string | null; status: string | null }
export interface AdminWorkspaceDetail {
  entitlements: { features: Record<string, boolean>; limits: Record<string, number | null> };
  subscription: { plan_id: string | null; status: string } | null;
  feature_overrides: Array<{ feature_key: string; enabled: number; note: string; created_at: string }>;
  limit_overrides: Array<{ metric_key: string; limit_value: number | null; note: string; created_at: string }>;
}
export interface AuditEntry {
  id: number; action: string; target: string; detail: string; ts: string;
  actor: { id: string; email: string | null; name: string | null } | null;
}

const j = (data: unknown) => JSON.stringify(data);
const put = <T,>(path: string, data: unknown) => request<T>(path, { method: "PUT", body: j(data) });
const post = <T,>(path: string, data: unknown) => request<T>(path, { method: "POST", body: j(data) });
const del = <T,>(path: string) => request<T>(path, { method: "DELETE" });

export const adminApi = {
  features: () => request<{ features: AdminFeature[] }>("/api/admin/features"),
  createFeature: (d: { key: string; title: string; description?: string }) => post<AdminFeature>("/api/admin/features", d),
  updateFeature: (key: string, d: { title?: string; description?: string; active?: boolean }) => put<AdminFeature>(`/api/admin/features/${key}`, d),
  deleteFeature: (key: string) => del<{ ok: true }>(`/api/admin/features/${key}`),

  metrics: () => request<{ usage_metrics: AdminMetric[] }>("/api/admin/usage-metrics"),
  createMetric: (d: { key: string; title: string; unit?: string; reset_period?: string }) => post<AdminMetric>("/api/admin/usage-metrics", d),
  updateMetric: (key: string, d: { title?: string; unit?: string; reset_period?: string; active?: boolean }) => put<AdminMetric>(`/api/admin/usage-metrics/${key}`, d),
  deleteMetric: (key: string) => del<{ ok: true }>(`/api/admin/usage-metrics/${key}`),

  plans: () => request<{ plans: AdminPlan[] }>("/api/admin/plans"),
  plan: (id: string) => request<AdminPlanDetail>(`/api/admin/plans/${id}`),
  createPlan: (d: AdminPlanInput) => post<AdminPlan>("/api/admin/plans", d),
  updatePlan: (id: string, d: AdminPlanInput) => put<AdminPlan>(`/api/admin/plans/${id}`, d),
  deletePlan: (id: string) => del<{ ok: true }>(`/api/admin/plans/${id}`),
  setPlanFeature: (id: string, key: string, enabled: boolean) => put(`/api/admin/plans/${id}/features/${key}`, { enabled }),
  clearPlanFeature: (id: string, key: string) => del(`/api/admin/plans/${id}/features/${key}`),
  setPlanLimit: (id: string, key: string, limit: number | null) => put(`/api/admin/plans/${id}/limits/${key}`, { limit }),
  clearPlanLimit: (id: string, key: string) => del(`/api/admin/plans/${id}/limits/${key}`),

  workspaces: (offset = 0, limit = 50) =>
    request<{ workspaces: AdminWorkspaceRow[]; total: number }>(`/api/admin/workspaces?limit=${limit}&offset=${offset}`),
  workspace: (id: string) => request<AdminWorkspaceDetail>(`/api/admin/workspaces/${id}/entitlements`),
  setSubscription: (id: string, plan_id: string | null, status: string) => put(`/api/admin/workspaces/${id}/subscription`, { plan_id, status }),
  setFeatureOverride: (id: string, key: string, enabled: boolean, note = "") => put(`/api/admin/workspaces/${id}/overrides/features/${key}`, { enabled, note }),
  clearFeatureOverride: (id: string, key: string) => del(`/api/admin/workspaces/${id}/overrides/features/${key}`),
  setLimitOverride: (id: string, key: string, limit: number | null, note = "") => put(`/api/admin/workspaces/${id}/overrides/limits/${key}`, { limit, note }),
  clearLimitOverride: (id: string, key: string) => del(`/api/admin/workspaces/${id}/overrides/limits/${key}`),

  overview: () => request<Rec>("/api/admin/overview"),
  users: (q = "", offset = 0, limit = 50) => request<Rec>(`/api/admin/users?limit=${limit}&offset=${offset}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
  setUserRole: (id: string, role: string) => put(`/api/admin/users/${id}/role`, { role }),
  audit: (offset = 0, limit = 50) => request<{ audit: AuditEntry[]; total: number }>(`/api/admin/audit?limit=${limit}&offset=${offset}`),
};

export const api = {
  plans: () => request<{ plans: PublicPlan[] }>("/api/plans"),
  getOnboarding: (workspaceId: string) => request<OnboardingProfile>(`/api/workspaces/${workspaceId}/onboarding`),
  saveOnboarding: (workspaceId: string, data: Partial<Omit<OnboardingProfile, "completed" | "completed_at">> & { complete?: boolean }) =>
    request<OnboardingProfile>(`/api/workspaces/${workspaceId}/onboarding`, { method: "PUT", body: JSON.stringify(data) }),

  signup: (email: string, password: string, name?: string) =>
    request<{ user: User; workspace: { id: string; name: string } }>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ email, password, name }),
    }),
  login: (email: string, password: string) =>
    request<MeResponse>("/api/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: () => request<void>("/api/auth/logout", { method: "POST" }),
  me: () => request<MeResponse>("/api/auth/me"),

  // ---- leads ----
  listLeads: (workspaceId: string, params: ListLeadsParams = {}) =>
    request<ListLeadsResponse>(
      `/api/workspaces/${workspaceId}/leads${qs({
        pipeline: params.pipeline,
        q: params.q,
        limit: params.limit,
        offset: params.offset,
      })}`,
    ),
  createLead: (workspaceId: string, data: LeadInput) =>
    request<Lead>(`/api/workspaces/${workspaceId}/leads`, { method: "POST", body: JSON.stringify(data) }),
  getLead: (workspaceId: string, leadId: string) =>
    request<Lead>(`/api/workspaces/${workspaceId}/leads/${leadId}`),
  updateLead: (workspaceId: string, leadId: string, data: LeadUpdateInput) =>
    request<Lead>(`/api/workspaces/${workspaceId}/leads/${leadId}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteLead: (workspaceId: string, leadId: string) =>
    request<{ ok: true }>(`/api/workspaces/${workspaceId}/leads/${leadId}`, { method: "DELETE" }),
  getLeadActivity: (workspaceId: string, leadId: string, params: { limit?: number; offset?: number } = {}) =>
    request<ListActivityResponse>(
      `/api/workspaces/${workspaceId}/leads/${leadId}/activity${qs({ limit: params.limit, offset: params.offset })}`,
    ),
  addLeadNote: (workspaceId: string, leadId: string, note: string) =>
    request<Lead>(`/api/workspaces/${workspaceId}/leads/${leadId}/notes`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  importLeadsCsv: (workspaceId: string, csv: string) =>
    request<ImportLeadsResponse>(`/api/workspaces/${workspaceId}/leads/import`, {
      method: "POST",
      body: JSON.stringify({ csv }),
    }),

  // ---- lead tasks (per-lead) ----
  createLeadTask: (workspaceId: string, leadId: string, data: LeadTaskInput) =>
    request<LeadTask>(`/api/workspaces/${workspaceId}/leads/${leadId}/tasks`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
  updateLeadTask: (workspaceId: string, leadId: string, taskId: string, data: LeadTaskUpdateInput) =>
    request<LeadTask>(`/api/workspaces/${workspaceId}/leads/${leadId}/tasks/${taskId}`, {
      method: "PUT",
      body: JSON.stringify(data),
    }),
  deleteLeadTask: (workspaceId: string, leadId: string, taskId: string) =>
    request<{ ok: true }>(`/api/workspaces/${workspaceId}/leads/${leadId}/tasks/${taskId}`, { method: "DELETE" }),

  // ---- tasks (workspace-wide) ----
  listWorkspaceTasks: (workspaceId: string, params: { done?: boolean; limit?: number; offset?: number } = {}) =>
    request<ListTasksResponse>(
      `/api/workspaces/${workspaceId}/tasks${qs({
        done: params.done === undefined ? undefined : String(params.done),
        limit: params.limit,
        offset: params.offset,
      })}`,
    ),
};

// ---- generic workspace-scoped helpers (used by the simpler pages) ----
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type Rec = Record<string, any>;
const wsPath = (ws: string, p: string) => `/api/workspaces/${ws}/${p}`;
export const wsApi = {
  get: <T = Rec,>(ws: string, p: string) => request<T>(wsPath(ws, p)),
  post: <T = Rec,>(ws: string, p: string, data: unknown = {}) => request<T>(wsPath(ws, p), { method: "POST", body: JSON.stringify(data) }),
  put: <T = Rec,>(ws: string, p: string, data: unknown = {}) => request<T>(wsPath(ws, p), { method: "PUT", body: JSON.stringify(data) }),
  del: <T = Rec,>(ws: string, p: string) => request<T>(wsPath(ws, p), { method: "DELETE" }),
};
export const authApi = {
  forgot: (email: string) => request<Rec>("/api/auth/forgot-password", { method: "POST", body: JSON.stringify({ email }) }),
  reset: (token: string, newPassword: string) => request<Rec>("/api/auth/reset-password", { method: "POST", body: JSON.stringify({ token, newPassword }) }),
  verifyConfirm: (token: string) => request<Rec>("/api/auth/verify-email/confirm", { method: "POST", body: JSON.stringify({ token }) }),
  verifyRequest: () => request<Rec>("/api/auth/verify-email/request", { method: "POST" }),
  updateAccount: (name: string) => request<Rec>("/api/auth/account", { method: "PUT", body: JSON.stringify({ name }) }),
  changePassword: (currentPassword: string, newPassword: string) => request<Rec>("/api/auth/change-password", { method: "POST", body: JSON.stringify({ currentPassword, newPassword }) }),
};
