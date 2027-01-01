"""Live demonstration: Generate -> SEO Analysis -> Content Review -> Controlled Revision."""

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
from app.agents.improvement_workflow import ContentImprovementWorkflow  # noqa: E402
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
    """Demonstrate SEO analysis, hybrid Content Review, and a bounded revision pass."""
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
        workflow = ContentImprovementWorkflow(
            max_revisions=2,
            brand_profile_service=brand_service,
            gemini_service=gemini_service,
        )

        print("Step 1/4: Orchestrating Campaign Plan...", flush=True)
        orchestration = orchestrator.orchestrate(EXAMPLE_BRIEF, profile.id)
        print(f"Campaign Plan: {orchestration.campaign_plan.campaign_name}", flush=True)

        print("\nStep 2/4: Generating Blog + Running SEO & Review Workflow...", flush=True)
        blog_result = workflow.improve_blog(
            orchestration.campaign_plan,
            orchestration.brand_context,
        )
        print("=== SEO ANALYSIS REPORT ===", flush=True)
        print(json.dumps(blog_result.seo_report.model_dump(), indent=2), flush=True)

        print("\n=== BLOG REVIEW REPORT ===", flush=True)
        print(json.dumps(blog_result.review_report.model_dump(), indent=2), flush=True)
        print(f"Blog revisions performed: {blog_result.revisions_performed}", flush=True)

        print("\nStep 3/4: Generating & Reviewing Social Posts (LinkedIn, X)...", flush=True)
        for platform in ("LinkedIn", "X"):
            social_result = workflow.improve_social_post(
                orchestration.campaign_plan,
                orchestration.brand_context,
                platform,
            )
            print(f"\n=== {platform.upper()} REVIEW REPORT ===", flush=True)
            print(json.dumps(social_result.review_report.model_dump(), indent=2), flush=True)

        print("\nStep 4/4: Demonstrating Controlled Revision on a Flawed X Draft...", flush=True)
        flawed_x_draft = {
            "platform": "X",
            "post_text": (
                "Our Dorm-Ready Mini Glow Starter Kit is the best organic skincare option for "
                "busy college students who want clean beauty every single morning across campus, "
                "built with cold-pressed plant oils and plastic-free packaging to give you a "
                "gentle glow before your 8 AM class! Shop right now and share with everyone in your dorm!"
            ),  # Deliberately > 280 chars and missing CTA field to trigger deterministic revision
            "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
            "call_to_action": "",
        }
        revision_demo = workflow.improve_social_post(
            orchestration.campaign_plan,
            orchestration.brand_context,
            "X",
            initial_post=flawed_x_draft,
        )
        print(
            f"Initial Status: {revision_demo.history[0].review_report.overall_status} "
            f"(issues: {[i.description for i in revision_demo.history[0].review_report.issues_found]})",
            flush=True,
        )
        print(f"Revisions performed: {revision_demo.revisions_performed}", flush=True)
        print(f"Final Status: {revision_demo.review_report.overall_status}", flush=True)
        final_post_dict = (
            revision_demo.final_post.model_dump()
            if hasattr(revision_demo.final_post, "model_dump")
            else revision_demo.final_post
        )
        print("Final Revised X Post:", json.dumps(final_post_dict, indent=2), flush=True)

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
