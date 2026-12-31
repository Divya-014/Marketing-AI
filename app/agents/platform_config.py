"""Centralized platform configuration and constraints for social media content generation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlatformSpec:
    """Defines writing style, formatting rules, and hard limits for a social channel."""

    name: str
    max_characters: int
    recommended_max_characters: int
    max_hashtags: int
    tone_guidance: str
    formatting_rules: str


SUPPORTED_PLATFORMS: dict[str, PlatformSpec] = {
    "LinkedIn": PlatformSpec(
        name="LinkedIn",
        max_characters=3000,
        recommended_max_characters=1300,
        max_hashtags=5,
        tone_guidance=(
            "Insightful, credible, and value-driven while preserving the brand's core voice. "
            "Focus on why the product/story matters, practical benefits, and thoughtful engagement."
        ),
        formatting_rules=(
            "Open with a compelling 1-2 line hook, use short scannable paragraphs or concise bullet "
            "points with blank lines between sections, and place hashtags cleanly at the end."
        ),
    ),
    "Instagram": PlatformSpec(
        name="Instagram",
        max_characters=2200,
        recommended_max_characters=900,
        max_hashtags=10,
        tone_guidance=(
            "Warm, expressive, sensory, and lifestyle-oriented while matching the brand tone. "
            "Write as a companion caption to visual imagery or Reels."
        ),
        formatting_rules=(
            "Start with a scroll-stopping first line before the 'more' fold, keep paragraphs "
            "airy with line breaks, weave in a clear CTA, and keep hashtags targeted."
        ),
    ),
    "Facebook": PlatformSpec(
        name="Facebook",
        max_characters=5000,
        recommended_max_characters=500,
        max_hashtags=3,
        tone_guidance=(
            "Conversational, welcoming, and community-focused while staying true to the brand tone. "
            "Encourage replies, questions, or sharing with friends."
        ),
        formatting_rules=(
            "Keep paragraphs concise and approachable, highlight the key benefit early, include a "
            "natural community question or CTA, and use minimal hashtags (1-3)."
        ),
    ),
    "X": PlatformSpec(
        name="X",
        max_characters=280,
        recommended_max_characters=260,
        max_hashtags=2,
        tone_guidance=(
            "Punchy, direct, and high-clarity while preserving brand personality. "
            "Every word must earn its space."
        ),
        formatting_rules=(
            "Total post_text MUST be strictly <= 280 characters including spaces, CTA, and any "
            "inline punctuation. Keep hashtags to 1-2 and omit fluff."
        ),
    ),
}

DEFAULT_SOCIAL_PLATFORMS: tuple[str, ...] = ("LinkedIn", "Instagram", "Facebook", "X")

_PLATFORM_ALIASES: dict[str, str] = {
    "linkedin": "LinkedIn",
    "instagram": "Instagram",
    "ig": "Instagram",
    "facebook": "Facebook",
    "fb": "Facebook",
    "x": "X",
    "twitter": "X",
    "x (twitter)": "X",
    "twitter/x": "X",
}


def normalize_platform_name(platform: str) -> str:
    """Normalize user/config platform strings to canonical platform keys."""
    if not isinstance(platform, str) or not platform.strip():
        raise ValueError("Platform name must be a non-empty string.")
    key = platform.strip().lower()
    if key not in _PLATFORM_ALIASES:
        supported = ", ".join(DEFAULT_SOCIAL_PLATFORMS)
        raise ValueError(f"Unsupported platform {platform!r}. Supported platforms: {supported}.")
    return _PLATFORM_ALIASES[key]


def get_platform_spec(platform: str) -> PlatformSpec:
    """Return the PlatformSpec for a supported social media channel."""
    canonical = normalize_platform_name(platform)
    return SUPPORTED_PLATFORMS[canonical]
