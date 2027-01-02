"""Analytics service for metric calculation, historical storage, and summaries."""

from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy.orm import Session

from app.database.analytics_repository import AnalyticsRepository
from app.database.database import get_db_session
from app.database.models import AnalyticsMetric
from app.services.analytics_connectors import (
    AnalyticsConnector,
    SimulatedAnalyticsConnector,
)

SessionFactory = Callable[[], AbstractContextManager[Session]]


class AnalyticsValidationError(Exception):
    """Raised when invalid engagement metric inputs are supplied."""


def calculate_engagement_rate(
    *,
    likes: int,
    comments: int,
    shares: int,
    reach: int,
    impressions: int,
) -> float:
    """Calculate engagement rate percentage: ((likes + comments + shares) / reach) * 100.

    Falls back to impressions when reach is 0; returns 0.0 when both are 0.
    """
    for name, value in (
        ("likes", likes),
        ("comments", comments),
        ("shares", shares),
        ("reach", reach),
        ("impressions", impressions),
    ):
        if value < 0:
            raise AnalyticsValidationError(f"Metric '{name}' must be >= 0, got {value}.")

    interactions = likes + comments + shares
    denominator = reach if reach > 0 else impressions
    if denominator <= 0:
        return 0.0
    return round((interactions / denominator) * 100.0, 2)


class AnalyticsService:
    """Collects, persists, and summarizes historical engagement metrics."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory = get_db_session,
        repository: Optional[AnalyticsRepository] = None,
        connector: Optional[AnalyticsConnector] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repo = repository or AnalyticsRepository()
        self._connector = connector or SimulatedAnalyticsConnector()

    def record_metrics(
        self,
        *,
        content_id: str,
        platform: str,
        likes: int,
        comments: int,
        shares: int,
        reach: int,
        impressions: int,
        is_simulated: bool,
        data_source: str,
        campaign_name: Optional[str] = None,
        scheduled_job_id: Optional[int] = None,
        external_id: Optional[str] = None,
        collected_at: Optional[datetime] = None,
    ) -> AnalyticsMetric:
        """Compute engagement rate and persist a historical AnalyticsMetric snapshot."""
        clean_content_id = str(content_id or "").strip()
        clean_platform = str(platform or "").strip()
        if not clean_content_id or not clean_platform:
            raise AnalyticsValidationError("content_id and platform must be non-empty.")

        eng_rate = calculate_engagement_rate(
            likes=likes,
            comments=comments,
            shares=shares,
            reach=reach,
            impressions=impressions,
        )
        timestamp = collected_at or datetime.now(timezone.utc)
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)

        with self._session_factory() as session:
            metric = AnalyticsMetric(
                scheduled_job_id=scheduled_job_id,
                content_id=clean_content_id,
                campaign_name=campaign_name.strip() if campaign_name else None,
                platform=clean_platform,
                external_id=external_id,
                likes=likes,
                comments=comments,
                shares=shares,
                reach=reach,
                impressions=impressions,
                engagement_rate=eng_rate,
                is_simulated=bool(is_simulated),
                data_source=data_source.strip() or ("simulated_analytics" if is_simulated else "live_api"),
                collected_at=timestamp,
            )
            return self._repo.create_metric(session, metric)

    def collect_and_record_metrics(
        self,
        *,
        content_id: str,
        platform: str,
        campaign_name: Optional[str] = None,
        scheduled_job_id: Optional[int] = None,
        external_id: Optional[str] = None,
        connector: Optional[AnalyticsConnector] = None,
    ) -> AnalyticsMetric:
        """Fetch metrics from an AnalyticsConnector (simulated by default) and store them."""
        active_connector = connector or self._connector
        snapshot = active_connector.fetch_metrics(
            content_id=content_id,
            platform=platform,
            external_id=external_id,
        )
        return self.record_metrics(
            content_id=snapshot.content_id,
            platform=snapshot.platform,
            likes=snapshot.likes,
            comments=snapshot.comments,
            shares=snapshot.shares,
            reach=snapshot.reach,
            impressions=snapshot.impressions,
            is_simulated=snapshot.is_simulated,
            data_source=snapshot.data_source,
            campaign_name=campaign_name,
            scheduled_job_id=scheduled_job_id,
            external_id=snapshot.external_id,
            collected_at=snapshot.collected_at,
        )

    def get_post_metrics(
        self,
        content_id: str,
        *,
        platform: Optional[str] = None,
    ) -> list[AnalyticsMetric]:
        """Retrieve historical metric snapshots for a content item (optionally filtered by platform)."""
        with self._session_factory() as session:
            return self._repo.list_metrics(
                session,
                content_id=content_id,
                platform=platform,
            )

    @staticmethod
    def _aggregate_latest_snapshots(records: list[AnalyticsMetric]) -> dict[str, Any]:
        """Aggregate totals using the latest snapshot per (content_id, platform)."""
        latest_by_post: dict[tuple[str, str], AnalyticsMetric] = {}
        for rec in records:
            key = (rec.content_id, rec.platform)
            latest_by_post[key] = rec

        latest = list(latest_by_post.values())
        total_likes = sum(r.likes for r in latest)
        total_comments = sum(r.comments for r in latest)
        total_shares = sum(r.shares for r in latest)
        total_reach = sum(r.reach for r in latest)
        total_impressions = sum(r.impressions for r in latest)
        avg_engagement = calculate_engagement_rate(
            likes=total_likes,
            comments=total_comments,
            shares=total_shares,
            reach=total_reach,
            impressions=total_impressions,
        )
        contains_simulated = any(r.is_simulated for r in latest)
        all_simulated = bool(latest) and all(r.is_simulated for r in latest)

        return {
            "tracked_posts": len(latest),
            "total_snapshots": len(records),
            "likes": total_likes,
            "comments": total_comments,
            "shares": total_shares,
            "reach": total_reach,
            "impressions": total_impressions,
            "engagement_rate": avg_engagement,
            "contains_simulated_data": contains_simulated,
            "all_simulated": all_simulated,
        }

    def get_campaign_summary(self, campaign_name: str) -> dict[str, Any]:
        """Return campaign-level engagement totals and per-platform breakdown."""
        with self._session_factory() as session:
            records = self._repo.list_metrics(session, campaign_name=campaign_name)

        summary = self._aggregate_latest_snapshots(records)
        by_platform: dict[str, list[AnalyticsMetric]] = {}
        for rec in records:
            by_platform.setdefault(rec.platform, []).append(rec)

        summary["campaign_name"] = campaign_name
        summary["platforms"] = {
            plat: self._aggregate_latest_snapshots(plat_records)
            for plat, plat_records in by_platform.items()
        }
        return summary

    def get_platform_summary(self, platform: str) -> dict[str, Any]:
        """Return platform-level engagement summary across all tracked posts."""
        with self._session_factory() as session:
            records = self._repo.list_metrics(session, platform=platform)

        summary = self._aggregate_latest_snapshots(records)
        summary["platform"] = platform
        return summary
