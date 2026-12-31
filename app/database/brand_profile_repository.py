"""Repository layer for pure BrandProfile SQLAlchemy CRUD operations."""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database.models import BrandProfile, _utc_now


class BrandProfileRepository:
    """Encapsulates direct database queries for BrandProfile without business logic."""

    @staticmethod
    def create(session: Session, profile: BrandProfile) -> BrandProfile:
        """Persist a new BrandProfile instance in the active session."""
        session.add(profile)
        session.flush()
        session.refresh(profile)
        return profile

    @staticmethod
    def get_all(session: Session) -> list[BrandProfile]:
        """Return all BrandProfile records ordered by primary key."""
        stmt = select(BrandProfile).order_by(BrandProfile.id.asc())
        return list(session.scalars(stmt).all())

    @staticmethod
    def get_by_id(session: Session, profile_id: int) -> Optional[BrandProfile]:
        """Return a single BrandProfile by primary key, or None if not found."""
        return session.get(BrandProfile, profile_id)

    @staticmethod
    def get_by_name(session: Session, brand_name: str) -> Optional[BrandProfile]:
        """Return a single BrandProfile matching brand_name (case-insensitive), or None."""
        normalized = brand_name.strip().lower()
        stmt = select(BrandProfile).where(func.lower(BrandProfile.brand_name) == normalized)
        return session.scalars(stmt).first()

    @staticmethod
    def update(
        session: Session,
        profile: BrandProfile,
        updates: dict[str, Any],
    ) -> BrandProfile:
        """Apply field updates to an existing BrandProfile instance."""
        for field_name, value in updates.items():
            setattr(profile, field_name, value)
        profile.updated_at = _utc_now()
        session.flush()
        session.refresh(profile)
        return profile

    @staticmethod
    def delete(session: Session, profile: BrandProfile) -> None:
        """Delete an existing BrandProfile instance from the active session."""
        session.delete(profile)
        session.flush()
