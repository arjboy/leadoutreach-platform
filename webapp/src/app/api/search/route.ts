import { handle, decrypt, getSettings, HttpError } from "@/lib/server";
import { normalizePhone } from "@/lib/phone";
import { scoreLead } from "@/lib/scoring";

export const runtime = "nodejs";
export const maxDuration = 60;

interface Place { id: string; displayName?: { text: string }; formattedAddress?: string; internationalPhoneNumber?: string; nationalPhoneNumber?: string; websiteUri?: string; rating?: number; userRatingCount?: number; googleMapsUri?: string }

/** Lead search. Same query shape as the desktop ("<niche> in <city>"), served by the Google Places API with the user's own key. */
export const POST = handle(async (req, ctx) => {
  const { niche, city, projectId, pages = 3 } = await req.json();
  if (!niche?.trim() || !city?.trim()) throw new HttpError(400, "Niche and city are required");
  const s = await getSettings(ctx);
  if (!s.places_key_enc) throw new HttpError(400, "Add your Google Places API key in Settings first.", "no_key");
  const apiKey = decrypt(s.places_key_enc);
  const cc = s.country_code || "91";
  const threshold = Number(s.score_threshold) || 4.0, minReviews = Number(s.score_min_reviews) || 0;

  const { data: run } = await ctx.sb.from("lo_searches").insert({ user_id: ctx.userId, project_id: projectId ?? null, niche, city }).select("id").single();
  let token: string | undefined, found = 0, added = 0, dup = 0;
  try {
    for (let page = 0; page < Math.min(Number(pages) || 1, 3); page++) {
      const res = await fetch("https://places.googleapis.com/v1/places:searchText", {
        method: "POST",
        headers: { "content-type": "application/json", "X-Goog-Api-Key": apiKey,
          "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.internationalPhoneNumber,places.nationalPhoneNumber,places.websiteUri,places.rating,places.userRatingCount,places.googleMapsUri,nextPageToken" },
        body: JSON.stringify({ textQuery: `${niche} in ${city}`, pageSize: 20, ...(token ? { pageToken: token } : {}) }),
      });
      const j = await res.json();
      if (!res.ok) throw new HttpError(res.status === 403 || res.status === 400 ? 400 : 502, j?.error?.message || "Places API error");
      const places: Place[] = j.places || [];
      found += places.length;
      const rows = places.map((p) => {
        const phone = p.internationalPhoneNumber || p.nationalPhoneNumber || "";
        const website = p.websiteUri || "";
        return { user_id: ctx.userId, project_id: projectId ?? null, place_url: p.googleMapsUri || `places/${p.id}`, name: p.displayName?.text || "", phone, phone_norm: normalizePhone(phone, cc),
          website, address: p.formattedAddress || "", city, niche, rating: p.rating ?? null, reviews: p.userRatingCount ?? null,
          score: scoreLead(p.rating ?? null, website, p.userRatingCount ?? null, threshold, minReviews), source: "google_places" };
      });
      for (const row of rows) {
        const { error } = await ctx.sb.from("lo_leads").insert(row);
        if (!error) added++; else if (error.code === "23505") dup++; else throw new HttpError(500, error.message);
      }
      token = j.nextPageToken;
      if (!token) break;
      await new Promise((r) => setTimeout(r, 1500));
    }
    await ctx.sb.from("lo_searches").update({ finished_at: new Date().toISOString(), found, new_count: added, status: "done" }).eq("id", run!.id);
    return { found, added, duplicates: dup };
  } catch (e) {
    await ctx.sb.from("lo_searches").update({ finished_at: new Date().toISOString(), found, new_count: added, status: "failed" }).eq("id", run!.id);
    throw e;
  }
});
