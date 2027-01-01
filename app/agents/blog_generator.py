"""Long-form blog article generator grounded in CampaignPlan and BrandProfile."""

from __future__ import annotations

import json
from typing import Any, Optional

from pydantic import ValidationError

from app.agents.campaign_orchestrator import CampaignPlan
from app.agents.content_schemas import BlogArticle
from app.agents.utils import (
    AgentGenerationError,
    AgentInputError,
    check_prohibited_terms,
    parse_and_validate_json,
    resolve_brand_context,
)
from app.database.models import BrandProfile
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService, GeminiServiceError

BLOG_SYSTEM_INSTRUCTION = """
You are a senior Marketing Blog Content Writer.
Write a cohesive, engaging, long-form blog article grounded in the supplied CampaignPlan and BrandProfile.
Requirements:
- Maintain the exact brand_tone and speak directly to the target_audience.
- Highlight the campaign's product_or_service, key_message, and suggested_call_to_action.
- Include 3 to 5 substantial, well-structured body sections with descriptive headings.
- Incorporate preferred_keywords naturally and suggest relevant keywords.
- Strictly avoid every item in prohibited_words_or_topics.

Return ONLY valid JSON matching the requested schema. Do not include markdown fences or extra text.
""".strip()


class BlogContentAgent:
    """Generates structured long-form blog articles from a CampaignPlan and BrandProfile."""

    def __init__(
        self,
        gemini_service: Optional[GeminiService] = None,
        brand_profile_service: Optional[BrandProfileService] = None,
    ) -> None:
        self._gemini_service = gemini_service
        self._brand_service = brand_profile_service or BrandProfileService()

    def _get_gemini_service(self) -> GeminiService:
        if self._gemini_service is None:
            self._gemini_service = GeminiService()
        return self._gemini_service

    @staticmethod
    def _validate_campaign_plan(campaign_plan: CampaignPlan | dict[str, Any]) -> CampaignPlan:
        if isinstance(campaign_plan, CampaignPlan):
            return campaign_plan
        if isinstance(campaign_plan, dict):
            try:
                return CampaignPlan.model_validate(campaign_plan)
            except ValidationError as exc:
                raise AgentInputError(f"Invalid campaign_plan provided: {exc}") from exc
        raise AgentInputError(
            f"campaign_plan must be a CampaignPlan or dict, got {type(campaign_plan).__name__}."
        )

    @staticmethod
    def build_prompt(
        plan: CampaignPlan,
        brand_context: dict[str, Any],
        *,
        revision_feedback: Optional[str] = None,
        previous_draft: Optional[BlogArticle | dict[str, Any]] = None,
    ) -> str:
        """Construct a brand- and campaign-grounded prompt for long-form blog generation."""
        revision_block = ""
        if revision_feedback and revision_feedback.strip():
            prev_json = ""
            if previous_draft is not None:
                prev_payload = (
                    previous_draft.model_dump()
                    if isinstance(previous_draft, BlogArticle)
                    else previous_draft
                )
                prev_json = f"\nPREVIOUS DRAFT (JSON):\n{json.dumps(prev_payload, indent=2)}\n"
            revision_block = (
                f"{prev_json}\n"
                f"REVISION FEEDBACK TO ADDRESS:\n{revision_feedback.strip()}\n"
                "- Fix every issue raised above while keeping the article cohesive and on-brand.\n"
            )

        return (
            "Write a complete long-form marketing blog article for the campaign and brand below.\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"APPROVED CAMPAIGN PLAN (JSON):\n{json.dumps(plan.model_dump(), indent=2)}\n\n"
            "BLOG ARTICLE REQUIREMENTS:\n"
            "- Title must be compelling and aligned with brand_tone.\n"
            "- Introduction must hook target_audience and frame the core problem/opportunity.\n"
            "- Include 3-5 detailed sections with practical value and authentic storytelling.\n"
            "- Conclusion must summarize the takeaway smoothly.\n"
            "- call_to_action must align with campaign_plan.suggested_call_to_action.\n"
            "- suggested_keywords must reflect brand preferred_keywords and article topic.\n"
            "- NEVER use any prohibited_words_or_topics."
            f"{revision_block}"
        )

    def generate_blog(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        model_name: Optional[str] = None,
        revision_feedback: Optional[str] = None,
        previous_draft: Optional[BlogArticle | dict[str, Any]] = None,
    ) -> BlogArticle:
        """Generate and validate a long-form BlogArticle for the given campaign and brand."""
        validated_plan = self._validate_campaign_plan(campaign_plan)
        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        prompt = self.build_prompt(
            validated_plan,
            brand_context,
            revision_feedback=revision_feedback,
            previous_draft=previous_draft,
        )

        gemini = self._get_gemini_service()
        try:
            raw_response = gemini.generate_text(
                prompt,
                model_name=model_name,
                system_instruction=BLOG_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=BlogArticle,
                temperature=0.6,
            )
        except GeminiServiceError as exc:
            raise AgentGenerationError(f"Blog generation failed: {exc}") from exc

        article = parse_and_validate_json(raw_response, BlogArticle, "BlogArticle")

        texts_to_check = [
            article.title,
            article.introduction,
            article.conclusion,
            article.call_to_action,
            *article.suggested_keywords,
        ]
        for section in article.sections:
            texts_to_check.extend([section.heading, section.body])

        check_prohibited_terms(
            texts_to_check,
            brand_context.get("prohibited_words_or_topics", []),
        )
        return article
