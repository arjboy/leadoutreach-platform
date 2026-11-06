import { handle, HttpError } from "@/lib/server";

export const runtime = "nodejs";
export const maxDuration = 30;
const EMAIL = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;
const JUNK = /(\.(png|jpe?g|gif|svg|webp)$|sentry|example\.|wixpress|domain\.com|yourname|@2x)/i;

async function get(url: string): Promise<string> {
  const r = await fetch(url, { redirect: "follow", signal: AbortSignal.timeout(8000), headers: { "user-agent": "LeadOutreachBot/1.0 (+contact finder; respects robots.txt)" } });
  if (!r.ok || !/text\/html|text\/plain/.test(r.headers.get("content-type") || "")) return "";
  return (await r.text()).slice(0, 400_000);
}
async function allowed(base: URL, path: string): Promise<boolean> {
  try {
    const t = await get(new URL("/robots.txt", base).toString());
    let applies = false; const dis: string[] = [];
    for (const raw of t.split(/\r?\n/)) {
      const [k, ...v] = raw.split("#")[0].split(":"); const key = k.trim().toLowerCase(), val = v.join(":").trim();
      if (key === "user-agent") applies = val === "*";
      else if (applies && key === "disallow" && val) dis.push(val);
    }
    return !dis.some((d) => path.startsWith(d));
  } catch { return true; }
}

/** Website email finder (port of services/enrichment.py): home + contact pages only, robots.txt respected. */
export const POST = handle(async (req, { sb }) => {
  const { leadId } = await req.json();
  const { data: lead } = await sb.from("lo_leads").select("id,website,email").eq("id", leadId).single();
  if (!lead) throw new HttpError(404, "Lead not found");
  if (!lead.website) throw new HttpError(400, "This lead has no website");
  let base: URL;
  try { base = new URL(/^https?:\/\//i.test(lead.website) ? lead.website : `https://${lead.website}`); } catch { throw new HttpError(400, "Website URL is invalid"); }
  const found = new Set<string>();
  for (const p of ["/", "/contact", "/contact-us", "/about"]) {
    if (!(await allowed(base, p))) continue;
    try { const html = await get(new URL(p, base).toString()); (html.match(EMAIL) || []).forEach((e) => !JUNK.test(e) && found.add(e.toLowerCase())); } catch {}
    if (found.size >= 3) break;
  }
  const emails = [...found].slice(0, 5);
  if (emails.length && !lead.email) await sb.from("lo_leads").update({ email: emails[0], updated_at: new Date().toISOString() }).eq("id", lead.id);
  if (emails.length) await sb.from("lo_activity").insert({ lead_id: lead.id, kind: "enrich", detail: `Found ${emails.join(", ")}` });
  return { emails };
});
