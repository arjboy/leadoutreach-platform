// Port of leadgen/services/scoring.py. NULL rating is never treated as 0.
export const DEFAULT_THRESHOLD = 4.0;
export const LOW_RATING = 4.5;
export type Score = "High" | "Medium" | "Low";

export function scoreLead(rating: number | null | undefined, website: string | null | undefined,
  reviews: number | null | undefined, threshold = DEFAULT_THRESHOLD, minReviews = 0): Score {
  const hasSite = !!(website || "").trim();
  if (!hasSite && (rating == null || rating < threshold) && (reviews || 0) >= minReviews) return "High";
  if (hasSite && rating != null && rating >= LOW_RATING) return "Low";
  return "Medium";
}
