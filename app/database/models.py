"""SQLAlchemy ORM models for Marketing AI."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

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
