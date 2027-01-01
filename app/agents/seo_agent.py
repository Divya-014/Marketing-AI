"""SEO Analysis Agent for generated blog articles grounded in BrandProfile guidelines."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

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


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"'{field_name}' must be a non-empty string.")
    return cleaned


def _clean_non_empty_list(values: list[str], field_name: str) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_item in values:
        if not isinstance(raw_item, str):
            continue
        item = raw_item.strip()
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    if not cleaned:
        raise ValueError(f"'{field_name}' must contain at least one non-empty item.")
    return cleaned


def _normalize_slug(raw_slug: str) -> str:
    cleaned = raw_slug.strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    if not cleaned:
        raise ValueError("'suggested_url_slug' must contain alphanumeric characters.")
    return cleaned


class SEOAnalysisReport(BaseModel):
    """Structured SEO analysis and recommendations for a blog article."""

    model_config = ConfigDict(str_strip_whitespace=True)

    primary_keyword: str = Field(..., min_length=1, description="Primary target search keyword phrase.")
    secondary_keywords: list[str] = Field(..., min_length=1, description="Supporting related keywords.")
    seo_title: str = Field(..., min_length=1, description="Recommended search-friendly page title.")
    meta_description: str = Field(..., min_length=1, description="Concise search snippet summary.")
    suggested_url_slug: str = Field(..., min_length=1, description="Clean lowercase hyphenated URL slug.")
    content_readability_feedback: str = Field(
        ..., min_length=1, description="Actionable readability and structure assessment."
    )
    keyword_placement_recommendations: list[str] = Field(
        ..., min_length=1, description="Where and how to place keywords naturally."
    )
    heading_structure_recommendations: list[str] = Field(
        ..., min_length=1, description="Suggestions for H1/H2/H3 hierarchy and scannability."
    )
    internal_linking_suggestions: list[str] = Field(
        ..., min_length=1, description="Relevant internal topic/product link ideas."
    )
    seo_improvement_suggestions: list[str] = Field(
        ..., min_length=1, description="Concrete next SEO edits for the article."
    )

    @field_validator(
        "primary_keyword",
        "seo_title",
        "meta_description",
        "content_readability_feedback",
    )
    @classmethod
    def validate_required_strings(cls, value: str, info: Any) -> str:
        return _require_non_empty(value, info.field_name)

    @field_validator("suggested_url_slug")
    @classmethod
    def validate_url_slug(cls, value: str) -> str:
        return _normalize_slug(value)

    @field_validator(
        "secondary_keywords",
        "keyword_placement_recommendations",
        "heading_structure_recommendations",
        "internal_linking_suggestions",
        "seo_improvement_suggestions",
    )
    @classmethod
    def validate_lists(cls, value: list[str], info: Any) -> list[str]:
        return _clean_non_empty_list(value, info.field_name)


SEO_SYSTEM_INSTRUCTION = """
You are a senior Technical & Content SEO Strategist Agent.
Analyze the supplied BlogArticle and BrandProfile to produce practical, ethical SEO recommendations.
Rules:
- Ground primary_keyword and secondary_keywords in the brand's preferred_keywords and article topic.
- Keep seo_title concise (ideally 50-65 characters) and meta_description compelling (ideally 130-160 characters).
- Format suggested_url_slug in lowercase kebab-case (letters, numbers, hyphens only).
- Suggest realistic internal linking opportunities based on the brand's products_or_services and themes.
- Strictly avoid every word or topic in prohibited_words_or_topics.
- NEVER invent statistics, search volumes, external citations, or factual claims.
- NEVER claim or imply that keyword suggestions guarantee search engine rankings.

Return ONLY valid JSON matching the requested schema. Do not include markdown fences or extra text.
""".strip()


class SEOAgent:
    """Evaluates blog articles and returns structured, brand-safe SEO recommendations."""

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
    def _validate_blog_article(blog_article: BlogArticle | dict[str, Any]) -> BlogArticle:
        if isinstance(blog_article, BlogArticle):
            return blog_article
        if isinstance(blog_article, dict):
            try:
                return BlogArticle.model_validate(blog_article)
            except ValidationError as exc:
                raise AgentInputError(f"Invalid blog_article provided to SEOAgent: {exc}") from exc
        raise AgentInputError(
            f"blog_article must be a BlogArticle or dict, got {type(blog_article).__name__}."
        )

    @staticmethod
    def build_prompt(article: BlogArticle, brand_context: dict[str, Any]) -> str:
        """Construct a brand-grounded prompt for blog SEO analysis."""
        return (
            "Perform an SEO analysis of the blog article below using the brand guidelines.\n\n"
            f"BRAND PROFILE CONTEXT (JSON):\n{json.dumps(brand_context, indent=2)}\n\n"
            f"BLOG ARTICLE (JSON):\n{json.dumps(article.model_dump(), indent=2)}\n\n"
            "SEO ANALYSIS REQUIREMENTS:\n"
            "- Prioritize brand preferred_keywords where relevant to the article.\n"
            "- Avoid all prohibited_words_or_topics.\n"
            "- Do not fabricate traffic stats, search volumes, or ranking guarantees.\n"
            "- Provide concrete, actionable placement, heading, internal linking, and readability feedback."
        )

    def analyze_blog(
        self,
        blog_article: BlogArticle | dict[str, Any],
        brand_profile: BrandProfile | dict[str, Any] | int,
        *,
        model_name: Optional[str] = None,
    ) -> SEOAnalysisReport:
        """Analyze a generated blog article and return a validated SEOAnalysisReport."""
        validated_article = self._validate_blog_article(blog_article)
        brand_context = resolve_brand_context(brand_profile, self._brand_service)
        prompt = self.build_prompt(validated_article, brand_context)

        gemini = self._get_gemini_service()
        try:
            raw_response = gemini.generate_text(
                prompt,
                model_name=model_name,
                system_instruction=SEO_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=SEOAnalysisReport,
                temperature=0.3,
            )
        except GeminiServiceError as exc:
            raise AgentGenerationError(f"SEO analysis failed: {exc}") from exc

        report = parse_and_validate_json(raw_response, SEOAnalysisReport, "SEOAnalysisReport")

        texts_to_check = [
            report.primary_keyword,
            report.seo_title,
            report.meta_description,
            report.suggested_url_slug,
            report.content_readability_feedback,
            *report.secondary_keywords,
            *report.keyword_placement_recommendations,
            *report.heading_structure_recommendations,
            *report.internal_linking_suggestions,
            *report.seo_improvement_suggestions,
        ]
        check_prohibited_terms(
            texts_to_check,
            brand_context.get("prohibited_words_or_topics", []),
        )
        return report
