"""Pydantic schemas for generated blog articles, social media posts, and campaign packages."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.agents.campaign_orchestrator import CampaignPlan
from app.agents.platform_config import get_platform_spec, normalize_platform_name


def _require_non_empty_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be a non-empty string.")
    return cleaned


def _clean_list(values: list[str], field_name: str, *, prefix_hash: bool = False) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_item in values:
        if not isinstance(raw_item, str):
            continue
        item = raw_item.strip()
        if not item:
            continue
        if prefix_hash and not item.startswith("#"):
            item = f"#{item}"
        dedup_key = item.lower()
        if dedup_key not in seen:
            seen.add(dedup_key)
            cleaned.append(item)
    if not cleaned and not prefix_hash:
        raise ValueError(f"'{field_name}' must contain at least one non-empty item.")
    return cleaned


class BlogSection(BaseModel):
    """Represents one structured section inside a long-form blog article."""

    model_config = ConfigDict(str_strip_whitespace=True)

    heading: str = Field(..., min_length=1, description="Clear subheading for this section.")
    body: str = Field(..., min_length=1, description="Detailed paragraph(s) for this section.")

    @field_validator("heading", "body")
    @classmethod
    def validate_section_fields(cls, value: str, info: Any) -> str:
        return _require_non_empty_text(value, info.field_name)


class BlogArticle(BaseModel):
    """Structured long-form blog article generated from a CampaignPlan and BrandProfile."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(..., min_length=1, description="Compelling, brand-aligned blog title.")
    introduction: str = Field(..., min_length=1, description="Engaging opening paragraph(s).")
    sections: list[BlogSection] = Field(
        ..., min_length=1, description="Ordered body sections covering key angles."
    )
    conclusion: str = Field(..., min_length=1, description="Summarizing closing section.")
    call_to_action: str = Field(..., min_length=1, description="Clear next step for readers.")
    suggested_keywords: list[str] = Field(
        ..., min_length=1, description="Relevant topic/SEO keywords aligned with brand profile."
    )

    @field_validator("title", "introduction", "conclusion", "call_to_action")
    @classmethod
    def validate_text_fields(cls, value: str, info: Any) -> str:
        return _require_non_empty_text(value, info.field_name)

    @field_validator("suggested_keywords")
    @classmethod
    def validate_keywords(cls, value: list[str], info: Any) -> list[str]:
        return _clean_list(value, info.field_name)


class SocialMediaPost(BaseModel):
    """Structured platform-adapted social media post with enforced character constraints."""

    model_config = ConfigDict(str_strip_whitespace=True)

    platform: str = Field(..., min_length=1, description="Canonical platform: LinkedIn, Instagram, Facebook, or X.")
    post_text: str = Field(..., min_length=1, description="Ready-to-publish post body.")
    hashtags: list[str] = Field(default_factory=list, description="Platform-appropriate hashtags.")
    call_to_action: str = Field(..., min_length=1, description="Clear audience CTA.")
    character_count: int = Field(default=1, ge=1, description="Verified character length of post_text.")

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, value: str) -> str:
        return normalize_platform_name(value)

    @field_validator("post_text", "call_to_action")
    @classmethod
    def validate_required_text(cls, value: str, info: Any) -> str:
        return _require_non_empty_text(value, info.field_name)

    @field_validator("hashtags")
    @classmethod
    def normalize_hashtags(cls, value: list[str], info: Any) -> list[str]:
        return _clean_list(value, info.field_name, prefix_hash=True)

    @model_validator(mode="after")
    def enforce_platform_limits(self) -> "SocialMediaPost":
        spec = get_platform_spec(self.platform)
        actual_count = len(self.post_text)
        if actual_count > spec.max_characters:
            raise ValueError(
                f"{spec.name} post_text exceeds max character limit of {spec.max_characters} "
                f"(got {actual_count} characters)."
            )
        if len(self.hashtags) > spec.max_hashtags:
            raise ValueError(
                f"{spec.name} supports at most {spec.max_hashtags} hashtags in this configuration "
                f"(got {len(self.hashtags)})."
            )
        # Always store the exact measured character count rather than trusting LLM arithmetic.
        self.character_count = actual_count
        return self


class GeneratedCampaignPackage(BaseModel):
    """Combined output of Campaign Orchestrator, Blog Generator, and Social Media Generator."""

    marketing_brief: str
    brand_profile_id: int
    brand_name: str
    campaign_plan: CampaignPlan
    blog_article: BlogArticle
    social_posts: list[SocialMediaPost]
