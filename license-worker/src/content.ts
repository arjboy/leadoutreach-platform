import type { Env } from "./types";
import { cmpVersion } from "./util";

export interface AnnouncementOut {
  id: string;
  title: string;
  body: string;
  level: string;
  url: string | null;
  starts_at: number;
  expires_at: number | null;
  min_version: string | null;
  max_version: string | null;
  plan: string | null;
}

export interface ReleaseOut {
  latest_version: string;
  min_supported: string | null;
  download_url: string | null;
  notes: string | null;
  mandatory: boolean;
  enforce_after: number | null;
}

export function announcementApplies(
  a: { min_version: string | null; max_version: string | null; plan: string | null },
  plan: string,
  appVersion: string | null,
): boolean {
  if (a.plan && a.plan !== plan) return false;
  if (appVersion) {
    if (a.min_version && cmpVersion(appVersion, a.min_version) < 0) return false;
    if (a.max_version && cmpVersion(appVersion, a.max_version) > 0) return false;
  }
  return true;
}

export async function loadContent(
  env: Env,
  plan: string,
  appVersion: string | null,
  now: number,
): Promise<{ announcements: AnnouncementOut[]; release: ReleaseOut | null }> {
  const [ann, rel] = await env.DB.batch([
    env.DB.prepare(
      `SELECT id, title, body, level, url, starts_at, expires_at, min_version, max_version, plan
       FROM announcements
       WHERE enabled = 1 AND starts_at <= ?1 AND (expires_at IS NULL OR expires_at > ?1)
       ORDER BY created_at DESC LIMIT 25`,
    ).bind(now),
    env.DB.prepare(
      "SELECT latest_version, min_supported, download_url, notes, mandatory, enforce_after FROM releases ORDER BY id DESC LIMIT 1",
    ),
  ]);
  const announcements = (ann.results as unknown as AnnouncementOut[]).filter((a) =>
    announcementApplies(a, plan, appVersion),
  );
  const r = (rel.results as any[])[0];
  let release: ReleaseOut | null = null;
  if (r) {
    const forced = !!appVersion && !!r.min_supported && cmpVersion(appVersion, r.min_supported) < 0;
    release = {
      latest_version: r.latest_version,
      min_supported: r.min_supported ?? null,
      download_url: r.download_url ?? null,
      notes: r.notes ?? null,
      mandatory: !!r.mandatory || forced,
      enforce_after: r.enforce_after ?? null,
    };
  }
  return { announcements, release };
}
