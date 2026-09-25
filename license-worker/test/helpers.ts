import { env, exports } from "cloudflare:workers";
import { vi } from "vitest";

export const E = env as any;
export const ADMIN = { authorization: "Bearer " + E.ADMIN_TOKEN, "content-type": "application/json" };

export const hex = (c: string) => c.repeat(64);
export function machine(seed = "a", parts: Record<string, string> = {}): { id_hash: string; parts: Record<string, string> } {
  return {
    id_hash: hex(seed),
    parts: { guid: hex("1"), cpu: hex("2"), disk: hex("3"), board: hex("4"), ...parts },
  };
}

export async function call(path: string, init: RequestInit & { ip?: string; country?: string } = {}) {
  const headers = new Headers(init.headers as any);
  if (!headers.has("content-type")) headers.set("content-type", "application/json");
  headers.set("cf-connecting-ip", init.ip ?? "203.0.113.5");
  if (init.country) headers.set("cf-ipcountry", init.country);
  const res = await (exports as any).default.fetch(new Request("https://lic.test" + path, { ...init, headers }));
  const text = await res.text();
  let body: any = null;
  try {
    body = JSON.parse(text);
  } catch {}
  return { status: res.status, body, text, headers: res.headers };
}

export const post = (path: string, data: unknown, extra: any = {}) =>
  call(path, { method: "POST", body: JSON.stringify(data), ...extra });

export const admin = (method: string, path: string, data?: unknown, extra: any = {}) =>
  call("/admin/api" + path, {
    method,
    headers: ADMIN,
    body: data === undefined ? undefined : JSON.stringify(data),
    ...extra,
  });

export async function resetDb() {
  const tables = [
    "usage_reports", "usage_daily", "activation_log", "devices", "email_log", "admin_audit",
    "announcements", "releases", "rate_limits", "licenses", "orders", "skus",
  ];
  await E.DB.batch(tables.map((t) => E.DB.prepare(`DELETE FROM ${t}`)));
  await E.DB.prepare("DELETE FROM plans WHERE id NOT IN ('plan_trial','plan_starter','plan_pro','plan_unlimited')").run();
}

export async function makeKey(plan = "week", extra: Record<string, unknown> = {}) {
  const r = await admin("POST", "/licenses/generate", { count: 1, plan, ...extra });
  if (r.status !== 201) throw new Error("generate failed " + r.text);
  return { key: r.body.keys[0].key as string, id: r.body.keys[0].id as string };
}

export function activate(key: string, m = machine(), extra: Record<string, unknown> = {}) {
  return post("/v1/activate", { key, machine: m, app_version: "1.2.3", stats_opt_in: false, ...extra });
}
export function validate(token: string, m = machine(), extra: Record<string, unknown> = {}) {
  return post("/v1/validate", { token, machine: m, app_version: "1.2.3", ...extra });
}

export function setTime(sec: number) {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(sec * 1000);
}
export function realTime() {
  vi.useRealTimers();
}
