"""Live demonstration: Brief -> CampaignOrchestrator -> Blog + Social Content Generators."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agents.blog_generator import BlogContentAgent  # noqa: E402
from app.agents.campaign_orchestrator import (  # noqa: E402
    CampaignOrchestratorAgent,
    CampaignOrchestratorError,
)
from app.agents.platform_config import DEFAULT_SOCIAL_PLATFORMS  # noqa: E402
from app.agents.social_generator import SocialMediaContentAgent  # noqa: E402
from app.agents.utils import AgentError  # noqa: E402
from app.database import init_db  # noqa: E402
from app.services.brand_profile_service import (  # noqa: E402
    BrandProfileError,
    BrandProfileService,
)
from app.services.gemini_service import GeminiService  # noqa: E402

EXAMPLE_BRIEF = (
    "Launch a new organic skincare product targeting college students. "
    "The campaign should increase awareness and encourage first-time purchases."
)


def main() -> int:
    """Create a sample brand in SQLite, generate campaign + blog + social drafts, and print them."""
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

        gemini_service = GeminiService()
        orchestrator = CampaignOrchestratorAgent(
            brand_profile_service=brand_service,
            gemini_service=gemini_service,
        )
        blog_agent = BlogContentAgent(
            gemini_service=gemini_service,
            brand_profile_service=brand_service,
        )
        social_agent = SocialMediaContentAgent(
            gemini_service=gemini_service,
            brand_profile_service=brand_service,
        )

        print("Step 1/3: Generating Campaign Plan...", flush=True)
        orchestration = orchestrator.orchestrate(EXAMPLE_BRIEF, profile.id)
        print("=== 1. CAMPAIGN PLAN ===", flush=True)
        print(json.dumps(orchestration.campaign_plan.model_dump(), indent=2), flush=True)

        print("\nStep 2/3: Generating Blog Article...", flush=True)
        blog_article = blog_agent.generate_blog(
            orchestration.campaign_plan,
            orchestration.brand_context,
        )
        print("=== 2. GENERATED BLOG ARTICLE (DRAFT ONLY - NOT PUBLISHED) ===", flush=True)
        print(f"Title: {blog_article.title}\n", flush=True)
        print(f"Introduction:\n{blog_article.introduction}\n", flush=True)
        for idx, section in enumerate(blog_article.sections, start=1):
            print(f"Section {idx}: {section.heading}\n{section.body}\n", flush=True)
        print(f"Conclusion:\n{blog_article.conclusion}\n", flush=True)
        print(f"CTA: {blog_article.call_to_action}", flush=True)
        print(f"Suggested Keywords: {', '.join(blog_article.suggested_keywords)}", flush=True)

        print("\nStep 3/3: Generating Social Media Posts...", flush=True)
        social_posts = social_agent.generate_all_posts(
            orchestration.campaign_plan,
            orchestration.brand_context,
            platforms=DEFAULT_SOCIAL_PLATFORMS,
        )
        print("=== 3. GENERATED SOCIAL MEDIA POSTS (DRAFT ONLY - NOT PUBLISHED) ===", flush=True)
        for post in social_posts:
            print(f"\n--- {post.platform} ({post.character_count} chars) ---", flush=True)
            print(post.post_text, flush=True)
            print(f"Hashtags: {' '.join(post.hashtags)}", flush=True)
            print(f"CTA: {post.call_to_action}", flush=True)

        return 0
    except (BrandProfileError, CampaignOrchestratorError, AgentError) as exc:
        print(f"[Error] {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        if created_brand_id is not None:
            try:
                brand_service.delete_brand_profile(created_brand_id)
            except BrandProfileError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
