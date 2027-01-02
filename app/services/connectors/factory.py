"""Connector selection factory controlled explicitly by CONNECTOR_MODE."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv

from app.agents.platform_config import normalize_platform_name
from app.services.connectors.base import (
    BlogPublisherConnector,
    ConnectorConfigurationError,
    SocialPublisherConnector,
)
from app.services.connectors.linkedin import LinkedInConnector
from app.services.connectors.mock import (
    MockBlogPublisherConnector,
    MockSocialPublisherConnector,
)
from app.services.connectors.wordpress import WordPressConnector

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ConnectorMode = Literal["mock", "real"]


def get_connector_mode(override_mode: Optional[str] = None) -> ConnectorMode:
    """Resolve connector mode ('mock' or 'real') from configuration."""
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
    raw = (override_mode if override_mode is not None else os.getenv("CONNECTOR_MODE", "mock")).strip().lower()
    if raw not in ("mock", "real"):
        raise ConnectorConfigurationError(
            f"Unsupported CONNECTOR_MODE={raw!r}. Expected 'mock' or 'real'."
        )
    return raw  # type: ignore[return-value]


def get_blog_connector(
    *,
    mode: Optional[str] = None,
    status_db_path: Optional[Path | str] = None,
) -> BlogPublisherConnector:
    """Return the configured blog publisher connector (WordPress or clearly labeled Mock)."""
    resolved_mode = get_connector_mode(mode)
    if resolved_mode == "mock":
        return MockBlogPublisherConnector(status_db_path=status_db_path)
    return WordPressConnector()


def get_social_connector(
    platform: str,
    *,
    mode: Optional[str] = None,
    status_db_path: Optional[Path | str] = None,
) -> SocialPublisherConnector:
    """Return the configured social publisher connector for the given platform."""
    canonical = normalize_platform_name(platform)
    resolved_mode = get_connector_mode(mode)
    if resolved_mode == "mock":
        return MockSocialPublisherConnector(platform_name=canonical, status_db_path=status_db_path)

    if canonical == "LinkedIn":
        return LinkedInConnector()

    raise ConnectorConfigurationError(
        f"No real social publishing connector is implemented for {canonical!r} in Milestone 8. "
        "Real social publishing supports 'LinkedIn'; use CONNECTOR_MODE='mock' for simulated publishing."
    )
