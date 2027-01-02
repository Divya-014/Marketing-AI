"""SQLAlchemy ORM models for Marketing AI."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.database import Base


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class BrandProfile(Base):
    """Stores brand identity, voice, products, and guardrails for AI content generation."""

    __tablename__ = "brand_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    brand_name: Mapped[str] = mapped_column(String(150), nullable=False, unique=True, index=True)
    industry: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    target_audience: Mapped[str] = mapped_column(Text, nullable=False)
    brand_tone: Mapped[str] = mapped_column(String(200), nullable=False)
    products_or_services: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    preferred_keywords: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    preferred_hashtags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    prohibited_words_or_topics: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    def to_dict(self) -> dict[str, Any]:
        """Serialize the ORM instance to a plain JSON-friendly dictionary."""
        return {
            "id": self.id,
            "brand_name": self.brand_name,
            "industry": self.industry,
            "description": self.description,
            "target_audience": self.target_audience,
            "brand_tone": self.brand_tone,
            "products_or_services": list(self.products_or_services or []),
            "preferred_keywords": list(self.preferred_keywords or []),
            "preferred_hashtags": list(self.preferred_hashtags or []),
            "prohibited_words_or_topics": list(self.prohibited_words_or_topics or []),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def __repr__(self) -> str:
        return (
            f"BrandProfile(id={self.id!r}, brand_name={self.brand_name!r}, "
            f"industry={self.industry!r})"
        )


class ScheduledPublishJob(Base):
    """Persists approved content scheduled for future automated publishing."""

    __tablename__ = "scheduled_publish_jobs"
    __table_args__ = (
        Index("ix_scheduled_jobs_status_time", "status", "scheduled_at_utc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    campaign_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    brand_profile_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("brand_profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    content_type: Mapped[str] = mapped_column(String(20), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    content_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    approval_status: Mapped[str] = mapped_column(String(40), nullable=False)
    scheduled_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    timezone_name: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="scheduled", index=True)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at_utc: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    apscheduler_job_id: Mapped[Optional[str]] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        onupdate=_utc_now,
    )

    history_entries: Mapped[list["PublishHistory"]] = relationship(
        back_populates="scheduled_job",
        cascade="all, delete-orphan",
    )
    analytics_records: Mapped[list["AnalyticsMetric"]] = relationship(
        back_populates="scheduled_job",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "content_id": self.content_id,
            "campaign_name": self.campaign_name,
            "brand_profile_id": self.brand_profile_id,
            "content_type": self.content_type,
            "platform": self.platform,
            "content_payload": dict(self.content_payload or {}),
            "approval_status": self.approval_status,
            "scheduled_at_utc": self.scheduled_at_utc.isoformat() if self.scheduled_at_utc else None,
            "timezone_name": self.timezone_name,
            "status": self.status,
            "max_retries": self.max_retries,
            "retry_count": self.retry_count,
            "next_retry_at_utc": self.next_retry_at_utc.isoformat() if self.next_retry_at_utc else None,
            "last_error": self.last_error,
            "idempotency_key": self.idempotency_key,
            "apscheduler_job_id": self.apscheduler_job_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class PublishHistory(Base):
    """Audit trail of individual scheduling and publishing attempts per platform."""

    __tablename__ = "publish_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scheduled_job_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("scheduled_publish_jobs.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    content_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    campaign_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    content_type: Mapped[str] = mapped_column(String(20), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    scheduled_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_published_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    external_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    external_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
    )

    scheduled_job: Mapped[Optional[ScheduledPublishJob]] = relationship(
        back_populates="history_entries",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scheduled_job_id": self.scheduled_job_id,
            "content_id": self.content_id,
            "campaign_name": self.campaign_name,
            "content_type": self.content_type,
            "platform": self.platform,
            "scheduled_time": self.scheduled_time.isoformat() if self.scheduled_time else None,
            "actual_published_at": (
                self.actual_published_at.isoformat() if self.actual_published_at else None
            ),
            "status": self.status,
            "attempt_number": self.attempt_number,
            "retry_count": self.retry_count,
            "external_id": self.external_id,
            "external_url": self.external_url,
            "is_simulated": self.is_simulated,
            "error_type": self.error_type,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class AnalyticsMetric(Base):
    """Stores historical engagement metric snapshots per post and platform."""

    __tablename__ = "analytics_metrics"
    __table_args__ = (
        Index("ix_analytics_content_platform_time", "content_id", "platform", "collected_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scheduled_job_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("scheduled_publish_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    content_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    campaign_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True, index=True)
    platform: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    external_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    likes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    comments: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    shares: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reach: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    impressions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    engagement_rate: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    data_source: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="simulated_analytics",
    )
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        index=True,
    )

    scheduled_job: Mapped[Optional[ScheduledPublishJob]] = relationship(
        back_populates="analytics_records",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scheduled_job_id": self.scheduled_job_id,
            "content_id": self.content_id,
            "campaign_name": self.campaign_name,
            "platform": self.platform,
            "external_id": self.external_id,
            "likes": self.likes,
            "comments": self.comments,
            "shares": self.shares,
            "reach": self.reach,
            "impressions": self.impressions,
            "engagement_rate": self.engagement_rate,
            "is_simulated": self.is_simulated,
            "data_source": self.data_source,
            "collected_at": self.collected_at.isoformat() if self.collected_at else None,
        }
