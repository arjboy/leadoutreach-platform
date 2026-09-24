"""Developer helpers: synthetic data for perf tests and screenshots. Never used by the shipped UI."""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

CITIES = ["Mumbai", "Delhi", "Bengaluru", "Pune", "Jaipur", "Ahmedabad", "Kochi", "Indore", "Lucknow", "Chandigarh",
          "Hyderabad", "Chennai", "Surat", "Nagpur", "Bhopal", "Udaipur", "Patna", "Goa", "Mysuru", "Nashik"]
NICHES = ["Dentist", "Salon", "Gym", "Cafe", "Bakery", "Physiotherapist", "Architect", "Boutique", "Yoga studio",
          "Pet clinic", "Car detailing", "Florist", "Tailor", "Photographer", "Interior designer"]
WORDS = ["Sunrise", "Lotus", "Royal", "Green", "Urban", "Classic", "Star", "Golden", "Blue", "City", "Prime", "Happy",
         "Silver", "Modern", "Shree", "Om", "Elite", "Fresh", "Bright", "Nova"]


def populate(repo, n: int, seed: int = 7, days: int = 120, project_id=None) -> int:
    """Bulk-insert n synthetic leads (fast path, bypasses upsert). Returns rows inserted.

    ``project_id`` may be an id or a list of ids (leads are spread across them); None leaves project_id NULL.
    """
    rnd = random.Random(seed)
    now = datetime.now(timezone.utc)
    rows = []
    for i in range(n):
        city, niche = rnd.choice(CITIES), rnd.choice(NICHES)
        rating = None if rnd.random() < 0.15 else round(rnd.uniform(2.8, 5.0), 1)
        reviews = None if rating is None else rnd.randint(1, 2400)
        site = "" if rnd.random() < 0.55 else f"www.{rnd.choice(WORDS).lower()}{i}.in"
        has_site = bool(site)
        score = ("High" if not has_site and (rating is None or rating < 4.0) else
                 "Low" if has_site and rating is not None and rating >= 4.5 else "Medium")
        created = (now - timedelta(days=rnd.random() ** 1.6 * days, seconds=rnd.randint(0, 86400)))
        ts = created.strftime("%Y-%m-%d %H:%M:%S")
        pipeline = rnd.choices(["New", "Contacted", "Replied", "Won", "Lost"], [70, 16, 7, 3, 4])[0]
        status = {"New": "new", "Contacted": "sent", "Replied": "replied", "Won": "replied", "Lost": "sent"}[pipeline]
        phone_norm = f"91{9000000000 + i:010d}"[-12:]
        tags = rnd.choice(["", "", "", "walk-in", "follow-up", "priority,follow-up", "instagram"])
        rows.append((
            f"https://maps.google.com/?cid={10 ** 12 + i}", f"{rnd.choice(WORDS)} {niche} {i}",
            f"0{phone_norm[2:7]} {phone_norm[7:]}", phone_norm,
            f"hello@{rnd.choice(WORDS).lower()}{i}.in" if rnd.random() < 0.2 else "", site, "",
            f"{rnd.randint(1, 300)}, {rnd.choice(WORDS)} Road, {city}", city, niche, rating, reviews, score, pipeline,
            status, tags, "", "maps", "", ts, ts, None,
            (project_id if not isinstance(project_id, (list, tuple)) else rnd.choice(project_id)),
        ))
    cols = ("place_url, name, phone, phone_norm, email, website, instagram, address, city, niche, rating, reviews, "
            "score, pipeline, status, tags, notes, source, consent, created_at, updated_at, last_contacted, project_id")
    with repo.db.transaction() as c:
        c.executemany(f"INSERT OR IGNORE INTO leads({cols}) VALUES ({', '.join('?' * 23)})", rows)
    return n
