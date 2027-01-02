"""Repository layer for ScheduledPublishJob and PublishHistory SQLAlchemy queries."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import PublishHistory, ScheduledPublishJob, _utc_now


class SchedulingRepository:
    """Pure SQLAlchemy CRUD and query methods for scheduling and publish history."""

    @staticmethod
    def create_job(session: Session, job: ScheduledPublishJob) -> ScheduledPublishJob:
        session.add(job)
        session.flush()
        session.refresh(job)
        return job

    @staticmethod
    def get_job_by_id(session: Session, job_id: int) -> Optional[ScheduledPublishJob]:
        return session.get(ScheduledPublishJob, job_id)

    @staticmethod
    def get_job_by_idempotency_key(
        session: Session,
        idempotency_key: str,
    ) -> Optional[ScheduledPublishJob]:
        stmt = select(ScheduledPublishJob).where(
            ScheduledPublishJob.idempotency_key == idempotency_key
        )
        return session.scalars(stmt).first()

    @staticmethod
    def list_jobs(
        session: Session,
        *,
        status: Optional[str] = None,
        content_id: Optional[str] = None,
        platform: Optional[str] = None,
        campaign_name: Optional[str] = None,
    ) -> list[ScheduledPublishJob]:
        stmt = select(ScheduledPublishJob)
        if status is not None:
            stmt = stmt.where(ScheduledPublishJob.status == status)
        if content_id is not None:
            stmt = stmt.where(ScheduledPublishJob.content_id == content_id)
        if platform is not None:
            stmt = stmt.where(ScheduledPublishJob.platform == platform)
        if campaign_name is not None:
            stmt = stmt.where(ScheduledPublishJob.campaign_name == campaign_name)
        stmt = stmt.order_by(ScheduledPublishJob.scheduled_at_utc.asc(), ScheduledPublishJob.id.asc())
        return list(session.scalars(stmt).all())

    @staticmethod
    def list_pending_jobs(session: Session) -> list[ScheduledPublishJob]:
        stmt = (
            select(ScheduledPublishJob)
            .where(ScheduledPublishJob.status == "scheduled")
            .order_by(ScheduledPublishJob.scheduled_at_utc.asc(), ScheduledPublishJob.id.asc())
        )
        return list(session.scalars(stmt).all())

    @staticmethod
    def update_job(
        session: Session,
        job: ScheduledPublishJob,
        **fields: object,
    ) -> ScheduledPublishJob:
        for key, value in fields.items():
            setattr(job, key, value)
        job.updated_at = _utc_now()
        session.flush()
        session.refresh(job)
        return job

    @staticmethod
    def add_history(session: Session, entry: PublishHistory) -> PublishHistory:
        session.add(entry)
        session.flush()
        session.refresh(entry)
        return entry

    @staticmethod
    def list_history(
        session: Session,
        *,
        scheduled_job_id: Optional[int] = None,
        content_id: Optional[str] = None,
        platform: Optional[str] = None,
    ) -> list[PublishHistory]:
        stmt = select(PublishHistory)
        if scheduled_job_id is not None:
            stmt = stmt.where(PublishHistory.scheduled_job_id == scheduled_job_id)
        if content_id is not None:
            stmt = stmt.where(PublishHistory.content_id == content_id)
        if platform is not None:
            stmt = stmt.where(PublishHistory.platform == platform)
        stmt = stmt.order_by(PublishHistory.id.asc())
        return list(session.scalars(stmt).all())

    @staticmethod
    def get_confirmed_history_for_job(
        session: Session,
        scheduled_job_id: int,
    ) -> Optional[PublishHistory]:
        stmt = (
            select(PublishHistory)
            .where(
                PublishHistory.scheduled_job_id == scheduled_job_id,
                PublishHistory.status.in_(("published", "simulated")),
            )
            .order_by(PublishHistory.id.desc())
        )
        return session.scalars(stmt).first()
