import { decryptSecret } from "./crypto";
import type { Env } from "./types";

export const PROVIDERS = ["anthropic", "openai"] as const;
export type Provider = (typeof PROVIDERS)[number];
// Defaults only; the workspace can set any model its own key has access to.
export const DEFAULT_MODEL: Record<Provider, string> = { anthropic: "claude-haiku-4-5-20251001", openai: "gpt-4o-mini" };

export interface ChatMsg {
  role: "user" | "assistant";
  content: string;
}

export type AiResult = { ok: true; text: string } | { ok: false; status: number; error: string };

/** Calls the provider with the workspace's own key. Never logs the key or the prompt. */
export async function callProvider(
  provider: Provider,
  apiKey: string,
  model: string,
  system: string,
  messages: ChatMsg[],
): Promise<AiResult> {
  try {
    if (provider === "anthropic") {
      const res = await fetch("https://api.anthropic.com/v1/messages", {
        method: "POST",
        headers: { "x-api-key": apiKey, "anthropic-version": "2023-06-01", "content-type": "application/json" },
        body: JSON.stringify({ model, max_tokens: 1500, system, messages }),
      });
      const data = (await res.json().catch(() => null)) as any;
      if (!res.ok) return { ok: false, status: res.status, error: String(data?.error?.message ?? `Provider error ${res.status}`).slice(0, 300) };
      const text = (data?.content ?? []).filter((b: any) => b.type === "text").map((b: any) => b.text).join("");
      return { ok: true, text };
    }
    const res = await fetch("https://api.openai.com/v1/chat/completions", {
      method: "POST",
      headers: { authorization: `Bearer ${apiKey}`, "content-type": "application/json" },
      body: JSON.stringify({ model, messages: [{ role: "system", content: system }, ...messages] }),
    });
    const data = (await res.json().catch(() => null)) as any;
    if (!res.ok) return { ok: false, status: res.status, error: String(data?.error?.message ?? `Provider error ${res.status}`).slice(0, 300) };
    return { ok: true, text: String(data?.choices?.[0]?.message?.content ?? "") };
  } catch (e) {
    return { ok: false, status: 502, error: "Could not reach the AI provider" };
  }
}

/** Finds the workspace's stored key (preferred provider first) and decrypts it. */
export async function loadKey(
  env: Env,
  workspaceId: string,
  prefer?: string,
): Promise<{ provider: Provider; apiKey: string; model: string } | null> {
  const rows = await env.DB.prepare(`SELECT provider, key_enc, model FROM ai_keys WHERE workspace_id = ?1 ORDER BY created_at ASC`)
    .bind(workspaceId)
    .all<{ provider: Provider; key_enc: string; model: string }>();
  const list = rows.results ?? [];
  const row = list.find((r) => r.provider === prefer) ?? list[0];
  if (!row) return null;
  return { provider: row.provider, apiKey: await decryptSecret(env, row.key_enc), model: row.model };
}

export async function businessContext(env: Env, workspaceId: string): Promise<string> {
  const p = await env.DB.prepare(`SELECT business_name, industry, location, offering, goals FROM workspace_profiles WHERE workspace_id = ?1`)
    .bind(workspaceId)
    .first<{ business_name: string; industry: string; location: string; offering: string; goals: string }>();
  const s = await env.DB.prepare(`SELECT brand FROM workspace_settings WHERE workspace_id = ?1`).bind(workspaceId).first<{ brand: string }>();
  const parts: string[] = [];
  if (p) {
    if (p.business_name) parts.push(`Business: ${p.business_name}`);
    if (p.industry) parts.push(`Industry: ${p.industry}`);
    if (p.location) parts.push(`Location: ${p.location}`);
    if (p.offering) parts.push(`Offers: ${p.offering}`);
    try {
      const g = JSON.parse(p.goals);
      if (Array.isArray(g) && g.length) parts.push(`Goals: ${g.join(", ")}`);
    } catch {}
  }
  if (s) {
    try {
      const b = JSON.parse(s.brand);
      if (b.tone) parts.push(`Brand tone: ${b.tone}`);
      if (b.description) parts.push(`Brand notes: ${b.description}`);
    } catch {}
  }
  return parts.join("\n");
}
