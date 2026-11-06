// Port of merge_template / looks_like_opt_out from leadgen/services/outreach.py
export const MERGE_TAGS = ["name", "first_name", "city", "niche", "my_name", "my_signature"] as const;
const TAG_RE = /\{([A-Za-z_][A-Za-z0-9_]*)\}/g;

export interface MergeLead { name?: string | null; city?: string | null; niche?: string | null }
export interface Sender { my_name?: string; my_signature?: string }

export function mergeTemplate(body: string, lead: MergeLead, sender: Sender = {}): string {
  if (!body) return "";
  const name = (lead.name || "").trim();
  const values: Record<string, string> = {
    name, first_name: name ? name.split(/\s+/)[0] : "", city: (lead.city || "").trim(), niche: (lead.niche || "").trim(),
    my_name: (sender.my_name || "").trim(), my_signature: (sender.my_signature || "").trim(),
  };
  return body.replace(TAG_RE, (m, k: string) => (k in values ? values[k] : m));
}

const OPT_OUT = ["stop", "unsubscribe", "opt out", "optout", "remove me", "don't message", "dont message",
  "do not message", "do not contact", "band karo", "mat bhejo"];
export function looksLikeOptOut(text: string): boolean {
  const t = " " + (text || "").toLowerCase().replace(/\s+/g, " ") + " ";
  return OPT_OUT.some((k) => new RegExp("(?<![a-z])" + k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![a-z])").test(t));
}
