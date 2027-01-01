"""Platform-adapted social media content generator grounded in CampaignPlan and BrandProfile."""

from __future__ import annotations

import json
from typing import Any, Iterable, Optional

from pydantic import ValidationError

from app.agents.campaign_orchestrator import CampaignPlan
from app.agents.content_schemas import SocialMediaPost
from app.agents.platform_config import (
    DEFAULT_SOCIAL_PLATFORMS,
    PlatformSpec,
    get_platform_spec,
)
from app.agents.utils import (
    AgentGenerationError,
    AgentInputError,
    AgentOutputValidationError,
    check_prohibited_terms,
    parse_and_validate_json,
    resolve_brand_context,
)
from app.database.models import BrandProfile
from app.services.brand_profile_service import BrandProfileService
from app.services.gemini_service import GeminiService, GeminiServiceError

SOCIAL_SYSTEM_INSTRUCTION = """
You are a senior Social Media Copywriter Agent.
Create a single platform-native social media post grounded in the CampaignPlan, BrandProfile, and PlatformSpec.
Requirements:
- Adapt writing style, structure, and pacing to the specific social platform.
- Preserve the brand's core brand_tone and target_audience.
- Respect the hard max_characters limit on post_text (never exceed it).
- Use only relevant, brand-aligned hashtags within max_hashtags.
- Strictly avoid every word or topic in prohibited_words_or_topics.
- Do NOT claim the post has been published.

Return ONLY valid JSON matching the requested schema. Do not include markdown fences or extra text.
""".strip()


class SocialMediaContentAgent:
    """Generates validated, platform-specific social posts for LinkedIn, Instagram, Facebook, and X."""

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
        spec: PlatformSpec,
        *,
        revision_feedback: Optional[str] = None,
        previous_draft: Optional[SocialMediaPost | dict[str, Any]] = None,
    ) -> str:
        """Construct a platform-specific prompt using centralized PlatformSpec rules."""
        revision_block = ""
        if revision_feedback and revision_feedback.strip():
            prev_json = ""
            if previous_draft is not None:
                prev_payload = (
                    previous_draft.model_dump()
                    if isinstance(previous_draft, SocialMediaPost)
                    else previous_draft
                )
                prev_json = f"\nPREVIOUS DRAFT (JSON):\n{json.dumps(prev_payload, indent=2)}\n"
            revision_block = (
                f"{prev_json}\n"
                f"REVISION FEEDBACK TO ADDRESS:\n{revision_feedback.strip()}\n"
                f"- Fix every issue while keeping post_text <= {spec.max_characters} characters.\n"
            )

        return (
            f"Generate a ready-to-review {spec.name} post for the campaign and brand below.\n\n"
            f"PLATFORM RULES ({spec.name}):\n"
            f"- Canonical platform value: {spec.name}\n"
            f"- Hard maximum character limit for post_text: {spec.max_characters} characters\n"
            f"- Recommended length for engagement: <= {spec.recommended_max_characters} characters\n"
            f"- Maximum number of hashtags: {spec.max_hashtags}\n"
            f"- Tone guidance: {spec.tone_guidance}\n"
            f"- Formatting rules: {spec.formatting_rules}\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"APPROVED CAMPAIGN PLAN (JSON):\n{json.dumps(plan.model_dump(), indent=2)}\n\n"
            "OUTPUT RULES:\n"
            f"- Set platform to {spec.name!r}.\n"
            f"- Keep post_text strictly <= {spec.max_characters} characters.\n"
            "- Prefer brand preferred_hashtags and keywords where natural.\n"
            "- NEVER include any prohibited_words_or_topics."
            f"{revision_block}"
        )

    def generate_post(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        platform: str,
        *,
        model_name: Optional[str] = None,
        revision_feedback: Optional[str] = None,
        previous_draft: Optional[SocialMediaPost | dict[str, Any]] = None,
    ) -> SocialMediaPost:
        """Generate and validate a single social media post for the specified platform."""
        validated_plan = self._validate_campaign_plan(campaign_plan)
        try:
            spec = get_platform_spec(platform)
        except ValueError as exc:
            raise AgentInputError(str(exc)) from exc

        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        prompt = self.build_prompt(
            validated_plan,
            brand_context,
            spec,
            revision_feedback=revision_feedback,
            previous_draft=previous_draft,
        )

        gemini = self._get_gemini_service()
        try:
            raw_response = gemini.generate_text(
                prompt,
                model_name=model_name,
                system_instruction=SOCIAL_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=SocialMediaPost,
                temperature=0.6,
            )
        except GeminiServiceError as exc:
            raise AgentGenerationError(
                f"{spec.name} social post generation failed: {exc}"
            ) from exc

        post = parse_and_validate_json(
            raw_response,
            SocialMediaPost,
            f"{spec.name} SocialMediaPost",
        )

        # Ensure the returned object matches the requested platform rather than drifting.
        if post.platform != spec.name:
            raise AgentOutputValidationError(
                f"Requested {spec.name} post, but model returned platform={post.platform!r}."
            )

        check_prohibited_terms(
            [post.post_text, post.call_to_action, *post.hashtags],
            brand_context.get("prohibited_words_or_topics", []),
        )
        return post

    def generate_all_posts(
        self,
        campaign_plan: CampaignPlan | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        platforms: Iterable[str] = DEFAULT_SOCIAL_PLATFORMS,
        *,
        model_name: Optional[str] = None,
    ) -> list[SocialMediaPost]:
        """Generate validated posts across all requested social platforms."""
        validated_plan = self._validate_campaign_plan(campaign_plan)
        brand_context = resolve_brand_context(brand_profile, self._brand_service)

        platform_list = list(platforms)
        if not platform_list:
            raise AgentInputError("At least one target platform must be provided.")

        posts: list[SocialMediaPost] = []
        for platform_name in platform_list:
            post = self.generate_post(
                validated_plan,
                brand_context,
                platform_name,
                model_name=model_name,
            )
            posts.append(post)
        return posts
