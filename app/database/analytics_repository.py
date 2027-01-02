"""Repository layer for historical AnalyticsMetric SQLAlchemy operations."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import AnalyticsMetric


class AnalyticsRepository:
    """Pure SQLAlchemy CRUD and query methods for AnalyticsMetric records."""

    @staticmethod
    def create_metric(session: Session, metric: AnalyticsMetric) -> AnalyticsMetric:
        session.add(metric)
        session.flush()
        session.refresh(metric)
        return metric

    @staticmethod
    def list_metrics(
        session: Session,
        *,
        content_id: Optional[str] = None,
        campaign_name: Optional[str] = None,
        platform: Optional[str] = None,
    ) -> list[AnalyticsMetric]:
        stmt = select(AnalyticsMetric)
        if content_id is not None:
            stmt = stmt.where(AnalyticsMetric.content_id == content_id)
        if campaign_name is not None:
            stmt = stmt.where(AnalyticsMetric.campaign_name == campaign_name)
        if platform is not None:
            stmt = stmt.where(AnalyticsMetric.platform == platform)
        stmt = stmt.order_by(AnalyticsMetric.collected_at.asc(), AnalyticsMetric.id.asc())
        return list(session.scalars(stmt).all())
