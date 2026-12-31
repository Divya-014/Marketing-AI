"""Live demonstration of the CampaignOrchestratorAgent using SQLite and Gemini."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agents.campaign_orchestrator import (  # noqa: E402
    CampaignOrchestratorAgent,
    CampaignOrchestratorError,
)
from app.database import init_db  # noqa: E402
from app.services.brand_profile_service import (  # noqa: E402
    BrandProfileError,
    BrandProfileService,
)

EXAMPLE_BRIEF = (
    "Launch a new organic skincare product targeting college students. "
    "The campaign should increase awareness and encourage first-time purchases."
)


def main() -> int:
    """Create a sample brand in SQLite, run the CampaignOrchestratorAgent, and print output."""
    init_db()
    brand_service = BrandProfileService()
    created_brand_id: int | None = None

    sample_brand = {
        "brand_name": "Verdant Glow Organics",
        "industry": "Organic Skincare & Clean Beauty",
        "description": (
            "Botanical skincare formulated with cold-pressed plant oils in plastic-free packaging."
        ),
        "target_audience": "Eco-conscious Gen Z and millennial shoppers seeking clean beauty.",
        "brand_tone": "Warm, educational, transparent, and approachable",
        "products_or_services": [
            "Botanical Gel Cleanser",
            "Rosehip Barrier Serum",
            "Dorm-Ready Mini Glow Starter Kit",
        ],
        "preferred_keywords": ["organic skincare", "clean beauty", "gentle glow"],
        "preferred_hashtags": ["#OrganicSkincare", "#CleanBeauty", "#GrowYourGlow"],
        "prohibited_words_or_topics": ["miracle cure", "synthetic fillers", "greenwashing"],
    }

    try:
        profile = brand_service.create_brand_profile(sample_brand)
        created_brand_id = profile.id

        agent = CampaignOrchestratorAgent(brand_profile_service=brand_service)
        result = agent.orchestrate(EXAMPLE_BRIEF, profile.id)

        print("=== 1. INPUT MARKETING BRIEF ===")
        print(result.marketing_brief)

        print("\n=== 2. RETRIEVED BRAND CONTEXT (FROM SQLITE) ===")
        print(json.dumps(result.brand_context, indent=2))

        print("\n=== 3. VALIDATED STRUCTURED CAMPAIGN PLAN ===")
        print(json.dumps(result.campaign_plan.model_dump(), indent=2))

        return 0
    except (BrandProfileError, CampaignOrchestratorError) as exc:
        print(f"[Error] {exc}", file=sys.stderr)
        return 1
    finally:
        if created_brand_id is not None:
            try:
                brand_service.delete_brand_profile(created_brand_id)
            except BrandProfileError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
