"""Shared utilities for AI agents: brand context extraction, JSON validation, and guardrails."""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.database.models import BrandProfile
from app.services.brand_profile_service import (
    BrandProfileError,
    BrandProfileNotFoundError,
    BrandProfileService,
    BrandProfileValidationError,
)

ModelT = TypeVar("ModelT", bound=BaseModel)


class AgentError(Exception):
    """Base exception shared by Marketing AI agents."""


class AgentInputError(AgentError):
    """Raised when caller inputs (brief, campaign plan, platform, or brand ID) are invalid."""


class AgentBrandNotFoundError(AgentError):
    """Raised when a requested BrandProfile does not exist in the database."""


class AgentGenerationError(AgentError):
    """Raised when the underlying LLM call fails."""


class AgentOutputValidationError(AgentError):
    """Raised when LLM output is malformed JSON or fails Pydantic schema validation."""


class AgentGuardrailError(AgentOutputValidationError):
    """Raised when generated content violates brand safety rules (e.g., prohibited topics)."""


def strip_markdown_fences(raw_text: str) -> str:
    """Remove accidental ```json ... ``` wrappers if an LLM includes them."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def parse_and_validate_json(raw_output: str, schema: type[ModelT], label: str) -> ModelT:
    """Parse raw LLM JSON output and validate strictly against a Pydantic schema."""
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise AgentOutputValidationError(f"Gemini returned an empty response for {label}.")

    cleaned = strip_markdown_fences(raw_output)
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise AgentOutputValidationError(
            f"Gemini returned invalid JSON for {label}: {exc}"
        ) from exc

    if not isinstance(payload, dict):
        raise AgentOutputValidationError(
            f"Expected a JSON object for {label}, got {type(payload).__name__}."
        )

    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        raise AgentOutputValidationError(
            f"Generated {label} failed schema validation: {exc}"
        ) from exc


def extract_brand_context(profile: BrandProfile | dict[str, Any]) -> dict[str, Any]:
    """Convert a BrandProfile ORM instance or dictionary into a normalized context dict."""
    if isinstance(profile, BrandProfile):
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
    if isinstance(profile, dict):
        required = ("brand_name", "industry", "description", "target_audience", "brand_tone")
        missing = [key for key in required if not str(profile.get(key, "")).strip()]
        if missing:
            raise AgentInputError(
                f"Brand context dictionary is missing required fields: {', '.join(missing)}."
            )
        return {
            "id": profile.get("id"),
            "brand_name": str(profile["brand_name"]).strip(),
            "industry": str(profile["industry"]).strip(),
            "description": str(profile["description"]).strip(),
            "target_audience": str(profile["target_audience"]).strip(),
            "brand_tone": str(profile["brand_tone"]).strip(),
            "products_or_services": list(profile.get("products_or_services") or []),
            "preferred_keywords": list(profile.get("preferred_keywords") or []),
            "preferred_hashtags": list(profile.get("preferred_hashtags") or []),
            "prohibited_words_or_topics": list(profile.get("prohibited_words_or_topics") or []),
        }
    raise AgentInputError(
        f"brand_profile must be a BrandProfile, dict, or positive integer ID, got {type(profile).__name__}."
    )


def resolve_brand_context(
    brand_profile: BrandProfile | dict[str, Any] | int,
    brand_service: BrandProfileService,
) -> dict[str, Any]:
    """Resolve a BrandProfile, dict, or profile ID into a validated brand context dict."""
    if isinstance(brand_profile, int) and not isinstance(brand_profile, bool):
        if brand_profile <= 0:
            raise AgentInputError(
                f"brand_profile_id must be a positive integer, got {brand_profile!r}."
            )
        try:
            orm_profile = brand_service.get_brand_profile_by_id(brand_profile)
        except BrandProfileValidationError as exc:
            raise AgentInputError(str(exc)) from exc
        except BrandProfileNotFoundError as exc:
            raise AgentBrandNotFoundError(str(exc)) from exc
        except BrandProfileError as exc:
            raise AgentError(f"Failed to load brand profile: {exc}") from exc
        return extract_brand_context(orm_profile)

    if isinstance(brand_profile, bool):
        raise AgentInputError("brand_profile_id cannot be a boolean.")

    return extract_brand_context(brand_profile)


def check_prohibited_terms(texts: list[str], prohibited_terms: list[str]) -> None:
    """Ensure generated copy does not contain any brand-prohibited words or topics."""
    if not prohibited_terms:
        return

    combined = "\n".join(t for t in texts if t).lower()
    violations: list[str] = []
    for raw_term in prohibited_terms:
        term = str(raw_term).strip()
        if not term:
            continue
        pattern = rf"(?<!\w){re.escape(term.lower())}(?!\w)"
        if re.search(pattern, combined):
            violations.append(term)

    if violations:
        raise AgentGuardrailError(
            "Generated content violated brand safety guardrails by including prohibited "
            f"words/topics: {', '.join(violations)}."
        )
