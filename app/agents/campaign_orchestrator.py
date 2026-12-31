"""Gemini-powered Campaign Orchestrator Agent grounded in SQLite brand profiles."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.database.models import BrandProfile
from app.services.brand_profile_service import (
    BrandProfileError,
    BrandProfileNotFoundError,
    BrandProfileService,
    BrandProfileValidationError,
)
from app.services.gemini_service import GeminiService, GeminiServiceError


class CampaignOrchestratorError(Exception):
    """Base exception for Campaign Orchestrator Agent failures."""


class CampaignInputError(CampaignOrchestratorError):
    """Raised when the marketing brief or brand_profile_id input is invalid."""


class CampaignBrandNotFoundError(CampaignOrchestratorError):
    """Raised when the requested BrandProfile does not exist in the database."""


class CampaignGenerationError(CampaignOrchestratorError):
    """Raised when the underlying Gemini LLM call fails."""


class CampaignOutputValidationError(CampaignOrchestratorError):
    """Raised when the LLM output is malformed JSON or fails Pydantic schema validation."""


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be a non-empty string.")
    return cleaned


def _clean_non_empty_list(values: list[str], field_name: str) -> list[str]:
    cleaned = [item.strip() for item in values if isinstance(item, str) and item.strip()]
    if not cleaned:
        raise ValueError(f"'{field_name}' must contain at least one non-empty item.")
    return cleaned


class ContentRequirement(BaseModel):
    """Deliverable specification for a single channel/format within a campaign."""

    model_config = ConfigDict(str_strip_whitespace=True)

    platform: str = Field(..., min_length=1, description="Target channel (e.g., Instagram, TikTok, Blog).")
    content_format: str = Field(..., min_length=1, description="Format such as Reel, Carousel, Thread, or Article.")
    deliverable_count: int = Field(..., ge=1, description="Planned number of assets for this format.")
    angle: str = Field(..., min_length=1, description="Creative angle or objective for these assets.")

    @field_validator("platform", "content_format", "angle")
    @classmethod
    def validate_text_fields(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, info.field_name)


class CampaignPlan(BaseModel):
    """Structured campaign strategy produced by the Campaign Orchestrator Agent."""

    model_config = ConfigDict(str_strip_whitespace=True)

    campaign_name: str = Field(..., min_length=1, description="Memorable title for the campaign.")
    campaign_objective: str = Field(..., min_length=1, description="Primary measurable marketing goal.")
    product_or_service: str = Field(..., min_length=1, description="Specific offering promoted in the campaign.")
    target_audience: str = Field(..., min_length=1, description="Audience segment aligned with brief and brand.")
    key_message: str = Field(..., min_length=1, description="Core positioning statement and value hook.")
    brand_tone: str = Field(..., min_length=1, description="Voice and style guidelines derived from brand profile.")
    suggested_platforms: list[str] = Field(..., min_length=1, description="Recommended channels for rollout.")
    content_requirements: list[ContentRequirement] = Field(
        ..., min_length=1, description="Channel-specific content deliverables."
    )
    suggested_call_to_action: str = Field(..., min_length=1, description="Primary CTA driving user action.")
    campaign_duration: str = Field(..., min_length=1, description="Recommended timeframe and pacing.")
    reasoning_summary: str = Field(
        ..., min_length=1, description="Explanation of how brief and brand constraints shaped the plan."
    )
    next_steps: list[str] = Field(..., min_length=1, description="Ordered execution steps for downstream teams.")

    @field_validator(
        "campaign_name",
        "campaign_objective",
        "product_or_service",
        "target_audience",
        "key_message",
        "brand_tone",
        "suggested_call_to_action",
        "campaign_duration",
        "reasoning_summary",
    )
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, info.field_name)

    @field_validator("suggested_platforms", "next_steps")
    @classmethod
    def validate_non_empty_lists(cls, value: list[str], info: Any) -> list[str]:
        return _clean_non_empty_list(value, info.field_name)


class CampaignOrchestrationResult(BaseModel):
    """Complete output envelope pairing input context with the validated CampaignPlan."""

    marketing_brief: str
    brand_profile_id: int
    brand_name: str
    model_name: str
    brand_context: dict[str, Any]
    campaign_plan: CampaignPlan


ORCHESTRATOR_SYSTEM_INSTRUCTION = """
You are a senior Marketing Campaign Orchestrator Agent.
Given a marketing brief and a brand profile retrieved from the database, reason carefully about:
1. Alignment between the brief's goal/audience and the brand's positioning, products, and tone.
2. Which social/content channels best fit that audience and objective.
3. Concrete content deliverables, messaging, call to action, timeline, and next steps.
4. Strict compliance with the brand's preferred keywords/hashtags and absolute avoidance of prohibited words or topics.

Return ONLY valid JSON matching the requested schema. Do not include markdown fences or extra commentary.
Do not invent fictional brand products that contradict the brand profile; ground recommendations in the provided brand context.
""".strip()


def _strip_markdown_fences(raw_text: str) -> str:
    """Remove accidental ```json ... ``` wrappers if an LLM includes them."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


class CampaignOrchestratorAgent:
    """Orchestrates brand-grounded campaign planning using SQLite and Gemini."""

    def __init__(
        self,
        brand_profile_service: Optional[BrandProfileService] = None,
        gemini_service: Optional[GeminiService] = None,
    ) -> None:
        self._brand_service = brand_profile_service or BrandProfileService()
        self._gemini_service = gemini_service

    def _get_gemini_service(self) -> GeminiService:
        """Lazily initialize GeminiService so DB/input validation fails fast without requiring an API key."""
        if self._gemini_service is None:
            self._gemini_service = GeminiService()
        return self._gemini_service

    @staticmethod
    def build_brand_context(profile: BrandProfile) -> dict[str, Any]:
        """Extract relevant brand fields from the ORM model into a clean context dictionary."""
        return {
            "id": profile.id,
            "brand_name": profile.brand_name,
            "industry": profile.industry,
            "description": profile.description,
            "target_audience": profile.target_audience,
            "brand_tone": profile.brand_tone,
            "products_or_services": list(profile.products_or_services or []),
            "preferred_keywords": list(profile.preferred_keywords or []),
            "preferred_hashtags": list(profile.preferred_hashtags or []),
            "prohibited_words_or_topics": list(profile.prohibited_words_or_topics or []),
        }

    @staticmethod
    def build_planning_prompt(marketing_brief: str, brand_context: dict[str, Any]) -> str:
        """Construct a context-aware reasoning prompt combining brand profile data and the user brief."""
        return (
            "Create a comprehensive, actionable marketing campaign plan based on the brand profile "
            "and marketing brief below.\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"MARKETING BRIEF:\n{marketing_brief.strip()}\n\n"
            "REQUIREMENTS:\n"
            "- Ground product_or_service, brand_tone, and messaging in the Brand Profile Context.\n"
            "- Incorporate preferred_keywords and preferred_hashtags where natural.\n"
            "- Strictly avoid all prohibited_words_or_topics in campaign messaging and CTAs.\n"
            "- Tailor suggested_platforms, content_requirements, and suggested_call_to_action "
            "to the specific audience and goal in the marketing brief.\n"
            "- Explain your strategic rationale clearly in reasoning_summary."
        )

    @staticmethod
    def parse_and_validate_plan(raw_output: str) -> CampaignPlan:
        """Parse LLM JSON output and validate strictly against CampaignPlan without fabricating defaults."""
        if not isinstance(raw_output, str) or not raw_output.strip():
            raise CampaignOutputValidationError("Gemini returned an empty campaign plan response.")

        cleaned = _strip_markdown_fences(raw_output)
        try:
            payload = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise CampaignOutputValidationError(
                f"Gemini returned invalid JSON for campaign plan: {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise CampaignOutputValidationError(
                f"Expected a JSON object for CampaignPlan, got {type(payload).__name__}."
            )

        try:
            return CampaignPlan.model_validate(payload)
        except ValidationError as exc:
            raise CampaignOutputValidationError(
                f"Generated campaign plan failed schema validation: {exc}"
            ) from exc

    def orchestrate(
        self,
        marketing_brief: str,
        brand_profile_id: int,
        *,
        model_name: Optional[str] = None,
    ) -> CampaignOrchestrationResult:
        """Retrieve brand context, invoke Gemini for planning, and return validated structured output."""
        if not isinstance(marketing_brief, str) or not marketing_brief.strip():
            raise CampaignInputError("Marketing brief must be a non-empty string.")

        if (
            isinstance(brand_profile_id, bool)
            or not isinstance(brand_profile_id, int)
            or brand_profile_id <= 0
        ):
            raise CampaignInputError(
                f"brand_profile_id must be a positive integer, got {brand_profile_id!r}."
            )

        try:
            profile = self._brand_service.get_brand_profile_by_id(brand_profile_id)
        except BrandProfileValidationError as exc:
            raise CampaignInputError(str(exc)) from exc
        except BrandProfileNotFoundError as exc:
            raise CampaignBrandNotFoundError(str(exc)) from exc
        except BrandProfileError as exc:
            raise CampaignOrchestratorError(f"Failed to load brand profile: {exc}") from exc

        brand_context = self.build_brand_context(profile)
        prompt = self.build_planning_prompt(marketing_brief, brand_context)

        gemini = self._get_gemini_service()
        try:
            raw_response = gemini.generate_text(
                prompt,
                model_name=model_name,
                system_instruction=ORCHESTRATOR_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=CampaignPlan,
                temperature=0.4,
            )
        except GeminiServiceError as exc:
            raise CampaignGenerationError(f"Campaign generation failed: {exc}") from exc

        plan = self.parse_and_validate_plan(raw_response)

        resolved_model = (model_name or getattr(gemini, "model_name", "configured-model")).strip()
        return CampaignOrchestrationResult(
            marketing_brief=marketing_brief.strip(),
            brand_profile_id=profile.id,
            brand_name=profile.brand_name,
            model_name=resolved_model,
            brand_context=brand_context,
            campaign_plan=plan,
        )

    def create_campaign_plan(
        self,
        marketing_brief: str,
        brand_profile_id: int,
        *,
        model_name: Optional[str] = None,
    ) -> CampaignPlan:
        """Convenience method returning only the validated CampaignPlan."""
        return self.orchestrate(
            marketing_brief=marketing_brief,
            brand_profile_id=brand_profile_id,
            model_name=model_name,
        ).campaign_plan
