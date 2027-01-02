"""Scheduling service, timezone normalization, and controlled retry policy."""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.platform_config import normalize_platform_name
from app.database.database import get_db_session
from app.database.models import PublishHistory, ScheduledPublishJob
from app.database.scheduling_repository import SchedulingRepository
from app.services.connectors.base import PublishResult
from app.tools.mcp_client import MCPClientError, MCPPublishingClient

SessionFactory = Callable[[], AbstractContextManager[Session]]

PERMANENT_ERROR_TYPES = frozenset(
    {
        "ValidationError",
        "ConnectorAuthError",
        "ConnectorConfigurationError",
        "ApprovalRequiredError",
        "ValueError",
    }
)
TRANSIENT_ERROR_TYPES = frozenset(
    {
        "ConnectorAPIError",
        "MCPClientError",
        "TimeoutError",
        "ConnectionError",
        "ConnectError",
        "RemoteProtocolError",
    }
)


class SchedulingError(Exception):
    """Base exception for content scheduling and execution failures."""


class SchedulingValidationError(SchedulingError):
    """Raised when schedule time, timezone, platform, or payload validation fails."""


class SchedulingApprovalError(SchedulingError):
    """Raised when attempting to schedule or publish unapproved content."""


class SchedulingNotFoundError(SchedulingError):
    """Raised when a scheduled job does not exist."""


class SchedulingStateError(SchedulingError):
    """Raised when an operation is invalid for the job's current lifecycle state."""


class SchedulingConflictError(SchedulingError):
    """Raised when an active duplicate job exists for the same idempotency key."""


@dataclass(frozen=True)
class RetryPolicy:
    """Configures exponential backoff and transient vs. permanent failure classification."""

    max_retries: int = 3
    base_delay_seconds: float = 2.0
    backoff_factor: float = 2.0
    max_delay_seconds: float = 300.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0.")
        if self.base_delay_seconds < 0 or self.backoff_factor < 1:
            raise ValueError("Invalid backoff configuration.")

    def compute_delay(self, retry_attempt: int) -> float:
        """Compute exponential backoff seconds for retry_attempt (1-indexed)."""
        if retry_attempt <= 0:
            return 0.0
        delay = self.base_delay_seconds * (self.backoff_factor ** (retry_attempt - 1))
        return float(min(self.max_delay_seconds, delay))

    @staticmethod
    def is_transient_failure(error_type: Optional[str], message: str) -> bool:
        """Distinguish temporary outages/rate limits from permanent auth/validation errors."""
        err_type = (error_type or "").strip()
        lowered = (message or "").lower()

        if err_type in PERMANENT_ERROR_TYPES:
            return False
        if any(code in lowered for code in ("http 400", "http 401", "http 403", "http 404", "invalid")):
            return False

        if err_type in TRANSIENT_ERROR_TYPES:
            return True
        if any(
            token in lowered
            for token in (
                "429",
                "500",
                "502",
                "503",
                "504",
                "timeout",
                "timed out",
                "rate limit",
                "temporar",
                "connection",
                "network error",
            )
        ):
            return True
        return False

    @staticmethod
    def is_uncertain_outcome(error_type: Optional[str], message: str) -> bool:
        """Return True when a request may have succeeded remotely before timing out/disconnecting."""
        err_type = (error_type or "").strip()
        lowered = (message or "").lower()
        return err_type in {"TimeoutError", "MCPClientError", "RemoteProtocolError"} or any(
            token in lowered for token in ("timed out", "timeout", "disconnected", "504")
        )


def parse_and_normalize_schedule_time(
    scheduled_time: datetime | str,
    timezone_name: str = "UTC",
    *,
    allow_past: bool = False,
    now_utc: Optional[datetime] = None,
) -> tuple[datetime, str]:
    """Validate an IANA timezone and normalize scheduled_time into timezone-aware UTC."""
    tz_clean = (timezone_name or "").strip()
    if not tz_clean:
        raise SchedulingValidationError("timezone_name cannot be empty.")
    try:
        tz = ZoneInfo(tz_clean)
    except ZoneInfoNotFoundError as exc:
        raise SchedulingValidationError(f"Invalid IANA timezone: {timezone_name!r}.") from exc

    if isinstance(scheduled_time, str):
        raw = scheduled_time.strip()
        if not raw:
            raise SchedulingValidationError("scheduled_time string cannot be empty.")
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SchedulingValidationError(
                f"Invalid ISO datetime format for scheduled_time: {scheduled_time!r}."
            ) from exc
    elif isinstance(scheduled_time, datetime):
        parsed = scheduled_time
    else:
        raise SchedulingValidationError(
            f"scheduled_time must be a datetime or ISO string, got {type(scheduled_time).__name__}."
        )

    if parsed.tzinfo is None:
        localized = parsed.replace(tzinfo=tz)
    else:
        localized = parsed.astimezone(tz)

    utc_dt = localized.astimezone(timezone.utc)
    reference_now = now_utc or datetime.now(timezone.utc)
    if not allow_past and utc_dt <= reference_now:
        raise SchedulingValidationError(
            f"Scheduled time ({utc_dt.isoformat()}) must be in the future."
        )
    return utc_dt, tz_clean


def _normalize_target_platform(content_type: str, platform: str) -> str:
    clean_type = content_type.strip().lower()
    if clean_type not in ("blog", "social"):
        raise SchedulingValidationError(
            f"content_type must be 'blog' or 'social', got {content_type!r}."
        )
    if clean_type == "blog":
        clean_plat = platform.strip()
        if not clean_plat:
            raise SchedulingValidationError("Blog platform cannot be empty (e.g., 'WordPress').")
        return "WordPress" if clean_plat.lower() == "wordpress" else clean_plat
    try:
        return normalize_platform_name(platform)
    except ValueError as exc:
        raise SchedulingValidationError(str(exc)) from exc


class SchedulingService:
    """Manages persistent publishing schedules, status history, and controlled retries."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory = get_db_session,
        repository: Optional[SchedulingRepository] = None,
        retry_policy: Optional[RetryPolicy] = None,
        mcp_client: Optional[MCPPublishingClient] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repo = repository or SchedulingRepository()
        self.retry_policy = retry_policy or RetryPolicy()
        self._mcp_client = mcp_client

    def _get_mcp_client(self) -> MCPPublishingClient:
        if self._mcp_client is None:
            self._mcp_client = MCPPublishingClient()
        return self._mcp_client

    def schedule_post(
        self,
        *,
        content_id: str,
        content_type: str,
        platform: str,
        content_payload: dict[str, Any],
        approval_status: str,
        scheduled_time: datetime | str,
        timezone_name: str = "UTC",
        campaign_name: Optional[str] = None,
        brand_profile_id: Optional[int] = None,
        max_retries: Optional[int] = None,
        idempotency_key: Optional[str] = None,
        allow_past: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> ScheduledPublishJob:
        """Validate approval & timezone, then persist a scheduled publishing job."""
        if str(approval_status).strip().lower() != "approved":
            raise SchedulingApprovalError(
                f"Cannot schedule unapproved content (approval_status={approval_status!r}). "
                "Human approval is required before scheduling."
            )

        clean_content_id = str(content_id or "").strip()
        if not clean_content_id:
            raise SchedulingValidationError("content_id must be a non-empty string.")
        if not isinstance(content_payload, dict) or not content_payload:
            raise SchedulingValidationError("content_payload must be a non-empty dictionary.")

        canonical_platform = _normalize_target_platform(content_type, platform)
        scheduled_at_utc, valid_tz = parse_and_normalize_schedule_time(
            scheduled_time,
            timezone_name,
            allow_past=allow_past,
            now_utc=now_utc,
        )

        resolved_retries = (
            self.retry_policy.max_retries if max_retries is None else int(max_retries)
        )
        if resolved_retries < 0:
            raise SchedulingValidationError("max_retries must be >= 0.")

        idem_key = (idempotency_key or f"{clean_content_id}:{canonical_platform}").strip()
        aps_job_id = f"publish-{uuid.uuid4().hex[:12]}"

        try:
            with self._session_factory() as session:
                existing = self._repo.get_job_by_idempotency_key(session, idem_key)
                if existing is not None and existing.status in (
                    "scheduled",
                    "publishing",
                    "published",
                    "simulated",
                ):
                    raise SchedulingConflictError(
                        f"A job with idempotency_key={idem_key!r} already exists "
                        f"(id={existing.id}, status={existing.status})."
                    )

                job = ScheduledPublishJob(
                    content_id=clean_content_id,
                    campaign_name=campaign_name.strip() if campaign_name else None,
                    brand_profile_id=brand_profile_id,
                    content_type=content_type.strip().lower(),
                    platform=canonical_platform,
                    content_payload=dict(content_payload),
                    approval_status="approved",
                    scheduled_at_utc=scheduled_at_utc,
                    timezone_name=valid_tz,
                    status="scheduled",
                    max_retries=resolved_retries,
                    retry_count=0,
                    idempotency_key=idem_key,
                    apscheduler_job_id=aps_job_id,
                )
                created = self._repo.create_job(session, job)
                self._repo.add_history(
                    session,
                    PublishHistory(
                        scheduled_job_id=created.id,
                        content_id=created.content_id,
                        campaign_name=created.campaign_name,
                        content_type=created.content_type,
                        platform=created.platform,
                        scheduled_time=created.scheduled_at_utc,
                        status="scheduled",
                        attempt_number=0,
                        retry_count=0,
                        is_simulated=False,
                    ),
                )
                return created
        except SchedulingError:
            raise
        except IntegrityError as exc:
            raise SchedulingConflictError(f"Duplicate schedule key {idem_key!r}.") from exc
        except SQLAlchemyError as exc:
            raise SchedulingError(f"Database error scheduling post: {exc}") from exc

    def schedule_campaign_posts(
        self,
        *,
        content_id: str,
        approval_status: str,
        scheduled_time: datetime | str,
        timezone_name: str = "UTC",
        blog_article: Optional[dict[str, Any]] = None,
        social_posts: Optional[list[dict[str, Any]]] = None,
        platform_schedules: Optional[dict[str, tuple[datetime | str, str]]] = None,
        campaign_name: Optional[str] = None,
        brand_profile_id: Optional[int] = None,
        max_retries: Optional[int] = None,
        allow_past: bool = False,
    ) -> list[ScheduledPublishJob]:
        """Schedule approved blog and/or multiple social platform posts independently."""
        if blog_article is None and not social_posts:
            raise SchedulingValidationError("Provide a blog_article and/or social_posts to schedule.")

        schedules = platform_schedules or {}
        jobs: list[ScheduledPublishJob] = []

        if blog_article is not None:
            wp_time, wp_tz = schedules.get("WordPress", (scheduled_time, timezone_name))
            jobs.append(
                self.schedule_post(
                    content_id=content_id,
                    content_type="blog",
                    platform="WordPress",
                    content_payload=blog_article,
                    approval_status=approval_status,
                    scheduled_time=wp_time,
                    timezone_name=wp_tz,
                    campaign_name=campaign_name,
                    brand_profile_id=brand_profile_id,
                    max_retries=max_retries,
                    allow_past=allow_past,
                )
            )

        for post in social_posts or []:
            plat = str(post.get("platform", "")).strip()
            p_time, p_tz = schedules.get(plat, (scheduled_time, timezone_name))
            jobs.append(
                self.schedule_post(
                    content_id=content_id,
                    content_type="social",
                    platform=plat,
                    content_payload=post,
                    approval_status=approval_status,
                    scheduled_time=p_time,
                    timezone_name=p_tz,
                    campaign_name=campaign_name,
                    brand_profile_id=brand_profile_id,
                    max_retries=max_retries,
                    allow_past=allow_past,
                )
            )
        return jobs

    def get_job(self, job_id: int) -> ScheduledPublishJob:
        with self._session_factory() as session:
            job = self._repo.get_job_by_id(session, job_id)
            if job is None:
                raise SchedulingNotFoundError(f"Scheduled job id={job_id} was not found.")
            return job

    def list_jobs(
        self,
        *,
        status: Optional[str] = None,
        content_id: Optional[str] = None,
        platform: Optional[str] = None,
        campaign_name: Optional[str] = None,
    ) -> list[ScheduledPublishJob]:
        with self._session_factory() as session:
            return self._repo.list_jobs(
                session,
                status=status,
                content_id=content_id,
                platform=platform,
                campaign_name=campaign_name,
            )

    def list_pending_jobs(self) -> list[ScheduledPublishJob]:
        with self._session_factory() as session:
            return self._repo.list_pending_jobs(session)

    def get_publish_history(
        self,
        *,
        scheduled_job_id: Optional[int] = None,
        content_id: Optional[str] = None,
        platform: Optional[str] = None,
    ) -> list[PublishHistory]:
        with self._session_factory() as session:
            return self._repo.list_history(
                session,
                scheduled_job_id=scheduled_job_id,
                content_id=content_id,
                platform=platform,
            )

    def reschedule_job(
        self,
        job_id: int,
        new_scheduled_time: datetime | str,
        timezone_name: Optional[str] = None,
        *,
        allow_past: bool = False,
        now_utc: Optional[datetime] = None,
    ) -> ScheduledPublishJob:
        """Reschedule a pending job to a new validated date/time and timezone."""
        with self._session_factory() as session:
            job = self._repo.get_job_by_id(session, job_id)
            if job is None:
                raise SchedulingNotFoundError(f"Scheduled job id={job_id} was not found.")
            if job.status != "scheduled":
                raise SchedulingStateError(
                    f"Only 'scheduled' jobs can be rescheduled (current status={job.status!r})."
                )

            target_tz = timezone_name or job.timezone_name
            utc_dt, valid_tz = parse_and_normalize_schedule_time(
                new_scheduled_time,
                target_tz,
                allow_past=allow_past,
                now_utc=now_utc,
            )
            updated = self._repo.update_job(
                session,
                job,
                scheduled_at_utc=utc_dt,
                timezone_name=valid_tz,
                next_retry_at_utc=None,
            )
            self._repo.add_history(
                session,
                PublishHistory(
                    scheduled_job_id=updated.id,
                    content_id=updated.content_id,
                    campaign_name=updated.campaign_name,
                    content_type=updated.content_type,
                    platform=updated.platform,
                    scheduled_time=updated.scheduled_at_utc,
                    status="scheduled",
                    attempt_number=0,
                    retry_count=updated.retry_count,
                    is_simulated=False,
                ),
            )
            return updated

    def cancel_job(self, job_id: int) -> ScheduledPublishJob:
        """Cancel a pending scheduled job."""
        with self._session_factory() as session:
            job = self._repo.get_job_by_id(session, job_id)
            if job is None:
                raise SchedulingNotFoundError(f"Scheduled job id={job_id} was not found.")
            if job.status != "scheduled":
                raise SchedulingStateError(
                    f"Only 'scheduled' jobs can be cancelled (current status={job.status!r})."
                )
            updated = self._repo.update_job(
                session,
                job,
                status="cancelled",
                next_retry_at_utc=None,
            )
            self._repo.add_history(
                session,
                PublishHistory(
                    scheduled_job_id=updated.id,
                    content_id=updated.content_id,
                    campaign_name=updated.campaign_name,
                    content_type=updated.content_type,
                    platform=updated.platform,
                    scheduled_time=updated.scheduled_at_utc,
                    status="cancelled",
                    attempt_number=0,
                    retry_count=updated.retry_count,
                    is_simulated=False,
                ),
            )
            return updated

    def get_content_publish_summary(self, content_id: str) -> dict[str, Any]:
        """Summarize per-platform job states and detect partially_published outcomes."""
        jobs = self.list_jobs(content_id=content_id)
        if not jobs:
            raise SchedulingNotFoundError(f"No scheduled jobs found for content_id={content_id!r}.")

        statuses = [j.status for j in jobs]
        succeeded = sum(1 for s in statuses if s in ("published", "simulated"))
        failed = sum(1 for s in statuses if s == "failed")
        pending = sum(1 for s in statuses if s in ("scheduled", "publishing"))

        if succeeded > 0 and (failed > 0 or pending > 0):
            aggregate_status = "partially_published"
        elif succeeded == len(jobs):
            aggregate_status = "simulated" if all(s == "simulated" for s in statuses) else "published"
        elif failed == len(jobs):
            aggregate_status = "failed"
        elif all(s == "cancelled" for s in statuses):
            aggregate_status = "cancelled"
        else:
            aggregate_status = "scheduled"

        return {
            "content_id": content_id,
            "aggregate_status": aggregate_status,
            "total_jobs": len(jobs),
            "platforms": {j.platform: j.status for j in jobs},
        }

    def execute_job(
        self,
        job_id: int,
        *,
        mcp_client: Optional[MCPPublishingClient] = None,
        now_utc: Optional[datetime] = None,
    ) -> ScheduledPublishJob:
        """Execute a scheduled publish job via MCPPublishingClient with controlled retries."""
        client = mcp_client or self._get_mcp_client()
        exec_now = now_utc or datetime.now(timezone.utc)

        with self._session_factory() as session:
            job = self._repo.get_job_by_id(session, job_id)
            if job is None:
                raise SchedulingNotFoundError(f"Scheduled job id={job_id} was not found.")
            if job.approval_status != "approved":
                raise SchedulingApprovalError(
                    f"Job id={job_id} cannot execute without approval."
                )
            if job.status in ("published", "simulated", "cancelled"):
                return job

            # Duplicate-publish safeguard 1: already confirmed in PublishHistory.
            confirmed = self._repo.get_confirmed_history_for_job(session, job.id)
            if confirmed is not None:
                return self._repo.update_job(
                    session,
                    job,
                    status=confirmed.status,
                    next_retry_at_utc=None,
                )

            payload_snapshot = dict(job.content_payload)
            content_type = job.content_type
            platform = job.platform
            previous_error = job.last_error or ""
            attempt_number = job.retry_count + 1

            self._repo.update_job(session, job, status="publishing")

        # Duplicate-publish safeguard 2: probe status before re-posting if an external_id exists
        # from an uncertain prior attempt.
        tentative_id = str(payload_snapshot.get("tentative_external_id", "")).strip()
        if tentative_id and self.retry_policy.is_uncertain_outcome(None, previous_error):
            try:
                status_check = client.get_publish_status(
                    platform,
                    tentative_id,
                    content_type=content_type,
                )
                if status_check.status.lower() not in ("failed", "unknown"):
                    confirmed_status = "simulated" if status_check.is_simulated else "published"
                    with self._session_factory() as session:
                        job = self._repo.get_job_by_id(session, job_id)
                        assert job is not None
                        updated = self._repo.update_job(
                            session,
                            job,
                            status=confirmed_status,
                            next_retry_at_utc=None,
                            last_error=None,
                        )
                        self._repo.add_history(
                            session,
                            PublishHistory(
                                scheduled_job_id=updated.id,
                                content_id=updated.content_id,
                                campaign_name=updated.campaign_name,
                                content_type=updated.content_type,
                                platform=updated.platform,
                                scheduled_time=updated.scheduled_at_utc,
                                actual_published_at=exec_now,
                                status=confirmed_status,
                                attempt_number=attempt_number,
                                retry_count=updated.retry_count,
                                external_id=status_check.external_id,
                                external_url=status_check.external_url,
                                is_simulated=status_check.is_simulated,
                            ),
                        )
                        return updated
            except Exception:
                pass  # Fall through to normal publish attempt if status probe cannot confirm.

        try:
            if content_type == "blog":
                slug = str(payload_snapshot.get("slug", "")).strip()
                result = client.publish_blog(payload_snapshot, slug=slug)
            else:
                result = client.publish_social_post(payload_snapshot)
        except MCPClientError as exc:
            result = PublishResult(
                platform=platform,
                content_type=content_type,  # type: ignore[arg-type]
                status="failed",
                is_simulated=False,
                message=str(exc),
                error_type=type(exc).__name__,
            )
        except Exception as exc:
            result = PublishResult(
                platform=platform,
                content_type=content_type,  # type: ignore[arg-type]
                status="failed",
                is_simulated=False,
                message=str(exc),
                error_type=type(exc).__name__,
            )

        with self._session_factory() as session:
            job = self._repo.get_job_by_id(session, job_id)
            assert job is not None

            if result.status in ("published", "simulated"):
                updated = self._repo.update_job(
                    session,
                    job,
                    status=result.status,
                    next_retry_at_utc=None,
                    last_error=None,
                )
                self._repo.add_history(
                    session,
                    PublishHistory(
                        scheduled_job_id=updated.id,
                        content_id=updated.content_id,
                        campaign_name=updated.campaign_name,
                        content_type=updated.content_type,
                        platform=updated.platform,
                        scheduled_time=updated.scheduled_at_utc,
                        actual_published_at=exec_now,
                        status=result.status,
                        attempt_number=attempt_number,
                        retry_count=updated.retry_count,
                        external_id=result.external_id,
                        external_url=result.external_url,
                        is_simulated=result.is_simulated,
                    ),
                )
                return updated

            # Failure path: classify transient vs permanent.
            is_transient = self.retry_policy.is_transient_failure(
                result.error_type,
                result.message,
            )
            if is_transient and job.retry_count < job.max_retries:
                next_retry_count = job.retry_count + 1
                delay_seconds = self.retry_policy.compute_delay(next_retry_count)
                next_retry_at = exec_now + timedelta(seconds=delay_seconds)
                updated = self._repo.update_job(
                    session,
                    job,
                    status="scheduled",
                    retry_count=next_retry_count,
                    next_retry_at_utc=next_retry_at,
                    last_error=result.message,
                )
                self._repo.add_history(
                    session,
                    PublishHistory(
                        scheduled_job_id=updated.id,
                        content_id=updated.content_id,
                        campaign_name=updated.campaign_name,
                        content_type=updated.content_type,
                        platform=updated.platform,
                        scheduled_time=updated.scheduled_at_utc,
                        actual_published_at=exec_now,
                        status="failed",
                        attempt_number=attempt_number,
                        retry_count=next_retry_count,
                        is_simulated=result.is_simulated,
                        error_type=result.error_type,
                        error_message=(
                            f"{result.message} (scheduled retry {next_retry_count}/{job.max_retries} "
                            f"in {delay_seconds:.1f}s)"
                        ),
                    ),
                )
                return updated

            # Permanent failure or retries exhausted.
            updated = self._repo.update_job(
                session,
                job,
                status="failed",
                next_retry_at_utc=None,
                last_error=result.message,
            )
            self._repo.add_history(
                session,
                PublishHistory(
                    scheduled_job_id=updated.id,
                    content_id=updated.content_id,
                    campaign_name=updated.campaign_name,
                    content_type=updated.content_type,
                    platform=updated.platform,
                    scheduled_time=updated.scheduled_at_utc,
                    actual_published_at=exec_now,
                    status="failed",
                    attempt_number=attempt_number,
                    retry_count=updated.retry_count,
                    is_simulated=result.is_simulated,
                    error_type=result.error_type,
                    error_message=result.message,
                ),
            )
            return updated
