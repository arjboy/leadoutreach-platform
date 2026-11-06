// Port of Limits from leadgen/services/outreach.py (daily cap, delays, quiet hours, warm-up).
export interface Limits {
  daily_cap: number; min_delay_s: number; max_delay_s: number;
  quiet_start: number; quiet_end: number; warmup: boolean; warmup_start: number; warmup_step: number;
  stop_after_failures: number; history_window_days: number;
}
export const DEFAULT_LIMITS: Limits = {
  daily_cap: 30, min_delay_s: 45, max_delay_s: 120, quiet_start: 21, quiet_end: 9,
  warmup: false, warmup_start: 5, warmup_step: 5, stop_after_failures: 3, history_window_days: 30,
};
export const EMAIL_LIMITS: Partial<Limits> = { daily_cap: 40, min_delay_s: 20, max_delay_s: 60 };

export const capForDay = (l: Limits, dayIndex: number) =>
  l.warmup ? Math.min(l.daily_cap, l.warmup_start + l.warmup_step * (Math.max(1, dayIndex) - 1)) : l.daily_cap;

export function inQuietHours(l: Limits, hour: number): boolean {
  const { quiet_start: s, quiet_end: e } = l;
  if (s === e) return false;
  return s < e ? hour >= s && hour < e : hour >= s || hour < e;
}

/** Errors about the lead's data, not channel health: they do not count toward the consecutive-failure abort. */
export const NON_FATAL_ERRORS = new Set(["invalid_number", "invalid_email", "not_on_whatsapp"]);

export function limitsFromSettings(s: Record<string, string>, channel: "email" | "whatsapp"): Limits {
  const base = { ...DEFAULT_LIMITS, ...(channel === "email" ? EMAIL_LIMITS : {}) } as Limits;
  const n = (k: string, d: number) => { const v = Number(s[`${channel}_${k}`]); return Number.isFinite(v) && s[`${channel}_${k}`] !== undefined && s[`${channel}_${k}`] !== "" ? v : d; };
  return {
    daily_cap: n("daily_cap", base.daily_cap), min_delay_s: n("min_delay_s", base.min_delay_s), max_delay_s: n("max_delay_s", base.max_delay_s),
    quiet_start: n("quiet_start", base.quiet_start), quiet_end: n("quiet_end", base.quiet_end),
    warmup: (s[`${channel}_warmup`] || "") === "1", warmup_start: n("warmup_start", base.warmup_start), warmup_step: n("warmup_step", base.warmup_step),
    stop_after_failures: n("stop_after_failures", base.stop_after_failures), history_window_days: n("history_window_days", base.history_window_days),
  };
}
