from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..db.repo import Repo

DEFAULT_THRESHOLD = 4.0
LOW_RATING = 4.5


def score_lead(
    rating: float | None,
    website: str | None,
    reviews: int | None = None,
    threshold: float = DEFAULT_THRESHOLD,
    min_reviews: int = 0,
) -> str:
    has_site = bool((website or "").strip())
    if not has_site and (rating is None or rating < threshold) and (reviews or 0) >= min_reviews:
        return "High"
    if has_site and rating is not None and rating >= LOW_RATING:
        return "Low"
    return "Medium"


def rescore_all(repo: "Repo", threshold: float = DEFAULT_THRESHOLD, min_reviews: int = 0) -> int:
    no_site = "TRIM(COALESCE(website, '')) = ''"
    sql = f"""
        UPDATE leads SET score = CASE
            WHEN {no_site} AND (rating IS NULL OR rating < ?) AND COALESCE(reviews, 0) >= ? THEN 'High'
            WHEN NOT ({no_site}) AND rating IS NOT NULL AND rating >= ? THEN 'Low'
            ELSE 'Medium' END
        WHERE score != CASE
            WHEN {no_site} AND (rating IS NULL OR rating < ?) AND COALESCE(reviews, 0) >= ? THEN 'High'
            WHEN NOT ({no_site}) AND rating IS NOT NULL AND rating >= ? THEN 'Low'
            ELSE 'Medium' END
    """
    params = (threshold, min_reviews, LOW_RATING) * 2
    with repo.db.transaction() as c:
        return c.execute(sql, params).rowcount
