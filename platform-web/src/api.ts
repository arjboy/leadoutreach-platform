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
};
