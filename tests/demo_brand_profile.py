"""Demonstration script showing real SQLite initialization and BrandProfile CRUD records."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import text

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database import DATABASE_URL, get_db_session, init_db  # noqa: E402
from app.services.brand_profile_service import (  # noqa: E402
    BrandProfileError,
    BrandProfileService,
)


def main() -> int:
    """Initialize SQLite, run full CRUD for a sample organic skincare brand, and print records."""
    print(f"Initializing database at: {DATABASE_URL}")
    init_db()
    service = BrandProfileService()

    sample_brand = {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": (
            "Botanical skincare formulated with cold-pressed plant oils in plastic-free packaging."
        ),
        "target_audience": "Eco-conscious consumers seeking gentle, ingredient-transparent skincare.",
        "brand_tone": "Warm, educational, transparent, and nature-inspired",
        "products_or_services": [
            "Rosehip Barrier Serum",
            "Chamomile Cream Cleanser",
            "Plantable Seed-Paper Gift Box",
        ],
        "preferred_keywords": ["organic skincare", "cold-pressed oils", "clean beauty"],
        "preferred_hashtags": ["OrganicSkincare", "#BareFaceEra", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "synthetic fillers", "greenwashing"],
    }

    created_id: int | None = None
    try:
        print("\n--- 1. CREATE Brand Profile ---")
        created = service.create_brand_profile(sample_brand)
        created_id = created.id
        print(json.dumps(created.to_dict(), indent=2))

        print("\n--- 2. RETRIEVE All & Query SQLite Directly ---")
        all_profiles = service.get_all_brand_profiles()
        print(f"Total profiles via service: {len(all_profiles)}")
        with get_db_session() as session:
            rows = session.execute(
                text("SELECT id, brand_name, industry, brand_tone FROM brand_profiles")
            ).mappings().all()
            print("Actual SQLite rows:", [dict(row) for row in rows])

        print("\n--- 3. UPDATE Brand Profile ---")
        updated = service.update_brand_profile(
            created.id,
            {
                "brand_tone": "Warm, science-backed botanical voice",
                "preferred_hashtags": ["#StripItDown", "#OrganicSkincare", "#GrowYourGlow"],
            },
        )
        print(json.dumps(updated.to_dict(), indent=2))

        print("\n--- 4. INVALID / MISSING ID ERROR HANDLING ---")
        for bad_id in (-1, 99999):
            try:
                service.get_brand_profile_by_id(bad_id)
            except BrandProfileError as exc:
                print(f"Handled id={bad_id!r} -> {type(exc).__name__}: {exc}")

        print("\n--- 5. DELETE Brand Profile ---")
        service.delete_brand_profile(created.id)
        created_id = None
        print(f"Remaining profiles after delete: {len(service.get_all_brand_profiles())}")
        return 0
    except BrandProfileError as exc:
        print(f"[BrandProfileError] {exc}", file=sys.stderr)
        return 1
    finally:
        # Ensure demo record is cleaned up if an intermediate step fails.
        if created_id is not None:
            try:
                service.delete_brand_profile(created_id)
            except BrandProfileError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
