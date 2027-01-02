"""Base interfaces, schemas, and exceptions for publishing platform connectors."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class ConnectorError(Exception):
    """Base exception for publishing connector errors."""


class ConnectorConfigurationError(ConnectorError):
    """Raised when required platform credentials or settings are missing or invalid."""


class ConnectorAuthError(ConnectorError):
    """Raised when the external platform rejects authentication or permissions (401/403)."""


class ConnectorAPIError(ConnectorError):
    """Raised when an external publishing API call fails or returns an unconfirmed response."""


PublishOutcomeStatus = Literal["published", "simulated", "failed"]


class PublishResult(BaseModel):
    """Structured result returned by blog and social publishing connectors."""

    platform: str
    content_type: Literal["blog", "social"]
    status: PublishOutcomeStatus
    is_simulated: bool
    external_id: Optional[str] = None
    external_url: Optional[str] = None
    message: str
    error_type: Optional[str] = None
    published_at: str = Field(default_factory=utc_now_iso)


class PublishStatusResult(BaseModel):
    """Structured status check result for a previously published item."""

    platform: str
    content_type: Literal["blog", "social"]
    external_id: str
    status: str
    is_simulated: bool
    external_url: Optional[str] = None
    details: str


class BlogPublisherConnector(ABC):
    """Abstract interface for blog CMS publishing connectors (e.g., WordPress or Mock)."""

    platform_name: str = "BlogCMS"

    @abstractmethod
    def publish_blog(self, article: dict[str, Any]) -> PublishResult:
        """Publish a structured blog article and return a confirmed PublishResult."""

    @abstractmethod
    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        """Retrieve publication status for a previously published blog post."""


class SocialPublisherConnector(ABC):
    """Abstract interface for social media publishing connectors (e.g., LinkedIn or Mock)."""

    platform_name: str = "Social"

    @abstractmethod
    def publish_social_post(self, post: dict[str, Any]) -> PublishResult:
        """Publish a structured social post and return a confirmed PublishResult."""

    @abstractmethod
    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        """Retrieve publication status for a previously published social post."""
