"""APScheduler engine managing background job registration, DB reload, and clean shutdown."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger

from app.database.models import ScheduledPublishJob
from app.services.scheduling_service import SchedulingService
from app.tools.mcp_client import MCPPublishingClient


class PublishingSchedulerEngine:
    """Wraps APScheduler BackgroundScheduler without starting on module import."""

    def __init__(
        self,
        scheduling_service: SchedulingService,
        *,
        mcp_client: Optional[MCPPublishingClient] = None,
        scheduler: Optional[BackgroundScheduler] = None,
    ) -> None:
        self._service = scheduling_service
        self._mcp_client = mcp_client
        self._scheduler = scheduler or BackgroundScheduler(timezone=timezone.utc)
        self._started = False

    @property
    def is_running(self) -> bool:
        return bool(self._started and self._scheduler.running)

    def start(self, *, reload_pending: bool = True) -> int:
        """Start APScheduler explicitly and optionally reload pending jobs from SQLite."""
        if not self._scheduler.running:
            self._scheduler.start()
        self._started = True
        if reload_pending:
            return self.reload_pending_jobs()
        return 0

    def shutdown(self, *, wait: bool = True) -> None:
        """Stop APScheduler cleanly."""
        if self._scheduler.running:
            self._scheduler.shutdown(wait=wait)
        self._started = False

    def __enter__(self) -> "PublishingSchedulerEngine":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown(wait=True)

    def get_registered_job_ids(self) -> list[str]:
        """Return currently registered APScheduler job IDs."""
        return [job.id for job in self._scheduler.get_jobs()]

    def _register_job(self, db_job: ScheduledPublishJob, *, replace_existing: bool = False) -> bool:
        """Register a pending DB job with APScheduler without duplicating existing jobs."""
        aps_id = db_job.apscheduler_job_id or f"publish-job-{db_job.id}"
        if not replace_existing and self._scheduler.get_job(aps_id) is not None:
            return False

        run_at = db_job.next_retry_at_utc or db_job.scheduled_at_utc
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if run_at < now:
            run_at = now

        self._scheduler.add_job(
            func=self._execute_scheduled_job,
            trigger=DateTrigger(run_date=run_at, timezone=timezone.utc),
            id=aps_id,
            args=[db_job.id],
            replace_existing=replace_existing,
            misfire_grace_time=3600,
        )
        return True

    def reload_pending_jobs(self) -> int:
        """Load all pending 'scheduled' jobs from SQLite without creating duplicates."""
        pending = self._service.list_pending_jobs()
        added = 0
        for db_job in pending:
            if self._register_job(db_job, replace_existing=False):
                added += 1
        return added

    def schedule_job(self, **schedule_kwargs: Any) -> ScheduledPublishJob:
        """Persist a scheduled job and register it in APScheduler if running."""
        db_job = self._service.schedule_post(**schedule_kwargs)
        if self.is_running:
            self._register_job(db_job, replace_existing=True)
        return db_job

    def reschedule_job(
        self,
        job_id: int,
        new_scheduled_time: datetime | str,
        timezone_name: Optional[str] = None,
        *,
        allow_past: bool = False,
    ) -> ScheduledPublishJob:
        """Update job time in SQLite and reschedule its APScheduler trigger."""
        updated = self._service.reschedule_job(
            job_id,
            new_scheduled_time,
            timezone_name,
            allow_past=allow_past,
        )
        if self.is_running:
            self._register_job(updated, replace_existing=True)
        return updated

    def cancel_job(self, job_id: int) -> ScheduledPublishJob:
        """Cancel a pending job in SQLite and remove it from APScheduler."""
        cancelled = self._service.cancel_job(job_id)
        aps_id = cancelled.apscheduler_job_id or f"publish-job-{cancelled.id}"
        if self._scheduler.get_job(aps_id) is not None:
            self._scheduler.remove_job(aps_id)
        return cancelled

    def _execute_scheduled_job(self, job_id: int) -> ScheduledPublishJob:
        """Background callback executed by APScheduler at the scheduled run_date."""
        updated = self._service.execute_job(job_id, mcp_client=self._mcp_client)
        if (
            self.is_running
            and updated.status == "scheduled"
            and updated.next_retry_at_utc is not None
        ):
            self._register_job(updated, replace_existing=True)
        return updated
