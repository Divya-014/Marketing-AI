"""Simple sequential workflow integrating Orchestrator, Blog Generator, and Social Generator."""

from __future__ import annotations

from typing import Iterable, Optional

from app.agents.blog_generator import BlogContentAgent
from app.agents.campaign_orchestrator import CampaignOrchestratorAgent
from app.agents.content_schemas import GeneratedCampaignPackage
from app.agents.platform_config import DEFAULT_SOCIAL_PLATFORMS
from app.agents.social_generator import SocialMediaContentAgent
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService


def run_content_generation_workflow(
    marketing_brief: str,
    brand_profile_id: int,
    *,
    platforms: Iterable[str] = DEFAULT_SOCIAL_PLATFORMS,
    brand_profile_service: Optional[BrandProfileService] = None,
    gemini_service: Optional[GeminiService] = None,
    model_name: Optional[str] = None,
) -> GeneratedCampaignPackage:
    """Execute: Brief -> CampaignOrchestrator -> CampaignPlan -> Blog + Social Content."""
    brand_service = brand_profile_service or BrandProfileService()

    orchestrator = CampaignOrchestratorAgent(
        brand_profile_service=brand_service,
        gemini_service=gemini_service,
    )
    orchestration = orchestrator.orchestrate(
        marketing_brief,
        brand_profile_id,
        model_name=model_name,
    )

    shared_gemini = gemini_service or orchestrator._get_gemini_service()
    blog_agent = BlogContentAgent(
        gemini_service=shared_gemini,
        brand_profile_service=brand_service,
    )
    social_agent = SocialMediaContentAgent(
        gemini_service=shared_gemini,
        brand_profile_service=brand_service,
    )
    blog_article = blog_agent.generate_blog(
        orchestration.campaign_plan,
        orchestration.brand_context,
        model_name=model_name,
    )
    social_posts = social_agent.generate_all_posts(
        orchestration.campaign_plan,
        orchestration.brand_context,
        platforms=platforms,
        model_name=model_name,
    )

    return GeneratedCampaignPackage(
        marketing_brief=orchestration.marketing_brief,
        brand_profile_id=orchestration.brand_profile_id,
        brand_name=orchestration.brand_name,
        campaign_plan=orchestration.campaign_plan,
        blog_article=blog_article,
        social_posts=social_posts,
    )
