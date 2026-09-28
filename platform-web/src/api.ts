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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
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
}
export interface Workspace {
  id: string;
  name: string;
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

export const api = {
  signup: (email: string, password: string, name?: string) =>
    request<{ user: User; workspace: Workspace }>("/api/auth/signup", {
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
