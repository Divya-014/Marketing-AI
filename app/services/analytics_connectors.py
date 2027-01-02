"""Extensible analytics connector interfaces and clearly labeled simulated connector."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field


class AnalyticsSnapshotPayload(BaseModel):
    """Raw engagement metrics retrieved from a platform analytics connector."""

    platform: str
    content_id: str
    external_id: Optional[str] = None
    likes: int = Field(..., ge=0)
    comments: int = Field(..., ge=0)
    shares: int = Field(..., ge=0)
    reach: int = Field(..., ge=0)
    impressions: int = Field(..., ge=0)
    is_simulated: bool
    data_source: str
    collected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AnalyticsConnector(ABC):
    """Abstract interface for retrieving engagement analytics per post and platform."""

    @abstractmethod
    def fetch_metrics(
        self,
        *,
        content_id: str,
        platform: str,
        external_id: Optional[str] = None,
    ) -> AnalyticsSnapshotPayload:
        """Fetch raw engagement metrics for a published item."""


class SimulatedAnalyticsConnector(AnalyticsConnector):
    """Generates deterministic, clearly labeled simulated analytics for local dev/testing."""

    def fetch_metrics(
        self,
        *,
        content_id: str,
        platform: str,
        external_id: Optional[str] = None,
    ) -> AnalyticsSnapshotPayload:
        """Return clearly labeled simulated engagement metrics (never real platform data)."""
        seed_input = f"{content_id}:{platform}:{external_id or 'none'}".encode("utf-8")
        digest = hashlib.sha256(seed_input).digest()

        reach = 400 + (int.from_bytes(digest[0:2], "big") % 1600)
        impressions = reach + 150 + (int.from_bytes(digest[2:4], "big") % 1000)
        likes = 15 + (int.from_bytes(digest[4:6], "big") % 120)
        comments = 2 + (digest[6] % 25)
        shares = 1 + (digest[7] % 20)

        return AnalyticsSnapshotPayload(
            platform=platform,
            content_id=content_id,
            external_id=external_id,
            likes=likes,
            comments=comments,
            shares=shares,
            reach=reach,
            impressions=impressions,
            is_simulated=True,
            data_source="simulated_analytics",
        )
