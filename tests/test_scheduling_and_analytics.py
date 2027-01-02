"""Unit tests for content scheduling, APScheduler lifecycle, retries, and analytics."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Generator
from unittest.mock import MagicMock

from sqlalchemy.orm import Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.database.database import create_sqlalchemy_engine, get_db_session, init_db  # noqa: E402
from app.services.analytics_connectors import (  # noqa: E402
    AnalyticsConnector,
    AnalyticsSnapshotPayload,
)
from app.services.analytics_service import (  # noqa: E402
    AnalyticsService,
    AnalyticsValidationError,
    calculate_engagement_rate,
)
from app.services.connectors.base import PublishResult, PublishStatusResult  # noqa: E402
from app.services.scheduler_engine import PublishingSchedulerEngine  # noqa: E402
from app.services.scheduling_service import (  # noqa: E402
    RetryPolicy,
    SchedulingApprovalError,
    SchedulingService,
    SchedulingStateError,
    SchedulingValidationError,
)


def _sample_blog_payload() -> dict[str, Any]:
    return {
        "title": "Simple Organic Skincare for Busy College Mornings",
        "introduction": "Start your semester with a gentle routine.",
        "sections": [{"heading": "Botanical Basics", "body": "Keep it simple and clean."}],
        "conclusion": "Healthy habits start with transparent ingredients.",
        "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit.",
        "slug": "simple-organic-skincare-college-mornings",
    }


def _sample_social_payload(platform: str = "LinkedIn") -> dict[str, Any]:
    return {
        "platform": platform,
        "post_text": f"Clean beauty for campus life ({platform})! #OrganicSkincare",
        "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
        "call_to_action": "Shop the starter kit today.",
    }


class TestSchedulingAndAnalytics(unittest.TestCase):
    """Verify scheduling, timezone handling, APScheduler reload, retries, and analytics."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        db_path = Path(self._temp_dir.name) / "test_sched_analytics.db"
        self.engine = create_sqlalchemy_engine(f"sqlite:///{db_path.as_posix()}")
        init_db(target_engine=self.engine)

        local_session_factory = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )

        @contextmanager
        def session_scope() -> Generator[Session, None, None]:
            with get_db_session(local_session_factory) as session:
                yield session

        self.session_factory = session_scope
        self.scheduling = SchedulingService(
            session_factory=self.session_factory,
            retry_policy=RetryPolicy(max_retries=2, base_delay_seconds=1.0, backoff_factor=2.0),
        )
        self.analytics = AnalyticsService(session_factory=self.session_factory)

    def tearDown(self) -> None:
        self.engine.dispose()
        self._temp_dir.cleanup()

    # --- Scheduling & Validation Tests ---

    def test_schedule_approved_post_and_reject_unapproved(self) -> None:
        future_utc = datetime.now(timezone.utc) + timedelta(hours=2)
        job = self.scheduling.schedule_post(
            content_id="post-100",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=future_utc,
            timezone_name="UTC",
            campaign_name="Dorm Glow Launch",
        )
        self.assertEqual(job.status, "scheduled")
        self.assertEqual(job.platform, "LinkedIn")
        self.assertEqual(job.timezone_name, "UTC")

        history = self.scheduling.get_publish_history(scheduled_job_id=job.id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].status, "scheduled")

        for bad_status in ("pending", "rejected", "Needs Revision", ""):
            with self.assertRaises(SchedulingApprovalError):
                self.scheduling.schedule_post(
                    content_id=f"post-bad-{bad_status}",
                    content_type="social",
                    platform="X",
                    content_payload=_sample_social_payload("X"),
                    approval_status=bad_status,
                    scheduled_time=future_utc,
                )

    def test_schedule_multiple_platforms_independently(self) -> None:
        future_time = datetime.now(timezone.utc) + timedelta(hours=3)
        jobs = self.scheduling.schedule_campaign_posts(
            content_id="camp-1",
            approval_status="approved",
            scheduled_time=future_time,
            timezone_name="UTC",
            blog_article=_sample_blog_payload(),
            social_posts=[
                _sample_social_payload("LinkedIn"),
                _sample_social_payload("X"),
            ],
            campaign_name="Dorm Glow Launch",
        )
        self.assertEqual([j.platform for j in jobs], ["WordPress", "LinkedIn", "X"])
        self.assertEqual(len({j.apscheduler_job_id for j in jobs}), 3)

    def test_reschedule_and_cancel_pending_job(self) -> None:
        t1 = datetime.now(timezone.utc) + timedelta(hours=2)
        t2 = datetime.now(timezone.utc) + timedelta(hours=5)
        job = self.scheduling.schedule_post(
            content_id="post-resched",
            content_type="social",
            platform="Instagram",
            content_payload=_sample_social_payload("Instagram"),
            approval_status="approved",
            scheduled_time=t1,
            timezone_name="UTC",
        )

        rescheduled = self.scheduling.reschedule_job(job.id, t2, timezone_name="America/New_York")
        self.assertEqual(rescheduled.timezone_name, "America/New_York")
        self.assertEqual(
            rescheduled.scheduled_at_utc.replace(tzinfo=None),
            t2.replace(tzinfo=None),
        )

        cancelled = self.scheduling.cancel_job(job.id)
        self.assertEqual(cancelled.status, "cancelled")

        with self.assertRaises(SchedulingStateError):
            self.scheduling.reschedule_job(job.id, t2 + timedelta(hours=1))
        with self.assertRaises(SchedulingStateError):
            self.scheduling.cancel_job(job.id)

    def test_timezone_handling_and_invalid_dates(self) -> None:
        # 2030-06-15 10:00 in Asia/Kolkata (+05:30) == 2030-06-15 04:30 UTC
        naive_ist = datetime(2030, 6, 15, 10, 0, 0)
        job = self.scheduling.schedule_post(
            content_id="post-ist",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=naive_ist,
            timezone_name="Asia/Kolkata",
        )
        stored_utc = job.scheduled_at_utc
        if stored_utc.tzinfo is None:
            stored_utc = stored_utc.replace(tzinfo=timezone.utc)
        self.assertEqual((stored_utc.hour, stored_utc.minute), (4, 30))

        with self.assertRaises(SchedulingValidationError):
            self.scheduling.schedule_post(
                content_id="post-bad-tz",
                content_type="social",
                platform="X",
                content_payload=_sample_social_payload("X"),
                approval_status="approved",
                scheduled_time=naive_ist,
                timezone_name="Invalid/Zone",
            )

        past_time = datetime.now(timezone.utc) - timedelta(minutes=10)
        with self.assertRaises(SchedulingValidationError):
            self.scheduling.schedule_post(
                content_id="post-past",
                content_type="social",
                platform="X",
                content_payload=_sample_social_payload("X"),
                approval_status="approved",
                scheduled_time=past_time,
                timezone_name="UTC",
            )

    # --- Execution, Retry & Partial Failure Tests ---

    def test_publishing_success_records_history_and_simulated_flag(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn (Simulated)",
            content_type="social",
            status="simulated",
            is_simulated=True,
            external_id="sim-li-123",
            external_url=None,
            message="[SIMULATED] Recorded LinkedIn post.",
        )

        job = self.scheduling.schedule_post(
            content_id="post-ok",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        executed = self.scheduling.execute_job(job.id, mcp_client=mock_client)

        self.assertEqual(executed.status, "simulated")
        self.assertEqual(executed.retry_count, 0)
        history = self.scheduling.get_publish_history(scheduled_job_id=job.id)
        self.assertEqual(history[-1].status, "simulated")
        self.assertTrue(history[-1].is_simulated)
        self.assertEqual(history[-1].external_id, "sim-li-123")
        self.assertIsNotNone(history[-1].actual_published_at)

    def test_temporary_failure_retries_with_backoff_and_succeeds(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.side_effect = [
            PublishResult(
                platform="LinkedIn",
                content_type="social",
                status="failed",
                is_simulated=False,
                message="LinkedIn rate limit exceeded (HTTP 429).",
                error_type="ConnectorAPIError",
            ),
            PublishResult(
                platform="LinkedIn",
                content_type="social",
                status="published",
                is_simulated=False,
                external_id="urn:li:share:999",
                external_url="https://www.linkedin.com/feed/update/urn:li:share:999",
                message="Published to LinkedIn.",
            ),
        ]

        job = self.scheduling.schedule_post(
            content_id="post-retry",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
            max_retries=2,
        )

        t0 = datetime(2030, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        after_first = self.scheduling.execute_job(job.id, mcp_client=mock_client, now_utc=t0)
        self.assertEqual(after_first.status, "scheduled")
        self.assertEqual(after_first.retry_count, 1)
        self.assertIsNotNone(after_first.next_retry_at_utc)
        self.assertEqual(self.scheduling.retry_policy.compute_delay(1), 1.0)
        self.assertEqual(self.scheduling.retry_policy.compute_delay(2), 2.0)

        after_second = self.scheduling.execute_job(
            job.id,
            mcp_client=mock_client,
            now_utc=t0 + timedelta(seconds=2),
        )
        self.assertEqual(after_second.status, "published")
        history = self.scheduling.get_publish_history(scheduled_job_id=job.id)
        self.assertEqual([h.status for h in history], ["scheduled", "failed", "published"])

    def test_uncertain_timeout_checks_status_to_prevent_duplicate_publish(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn",
            content_type="social",
            status="failed",
            is_simulated=False,
            message="Request timed out (504).",
            error_type="TimeoutError",
        )
        mock_client.get_publish_status.return_value = PublishStatusResult(
            platform="LinkedIn",
            content_type="social",
            external_id="urn:li:share:existing",
            status="PUBLISHED",
            is_simulated=False,
            external_url="https://www.linkedin.com/feed/update/urn:li:share:existing",
            details="Already live.",
        )

        payload = _sample_social_payload("LinkedIn")
        payload["tentative_external_id"] = "urn:li:share:existing"
        job = self.scheduling.schedule_post(
            content_id="post-dedup",
            content_type="social",
            platform="LinkedIn",
            content_payload=payload,
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        self.scheduling.execute_job(job.id, mcp_client=mock_client)
        res = self.scheduling.execute_job(job.id, mcp_client=mock_client)

        self.assertEqual(res.status, "published")
        self.assertEqual(mock_client.publish_social_post.call_count, 1)
        mock_client.get_publish_status.assert_called_once()

    def test_permanent_failure_does_not_retry(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn",
            content_type="social",
            status="failed",
            is_simulated=False,
            message="LinkedIn authentication failed (HTTP 401).",
            error_type="ConnectorAuthError",
        )

        job = self.scheduling.schedule_post(
            content_id="post-perm-fail",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
            max_retries=3,
        )
        result = self.scheduling.execute_job(job.id, mcp_client=mock_client)

        self.assertEqual(result.status, "failed")
        self.assertEqual(result.retry_count, 0)
        self.assertIsNone(result.next_retry_at_utc)

    def test_max_retry_exhaustion_marks_failed(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn",
            content_type="social",
            status="failed",
            is_simulated=False,
            message="Service temporarily unavailable (HTTP 503).",
            error_type="ConnectorAPIError",
        )

        job = self.scheduling.schedule_post(
            content_id="post-exhaust",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
            max_retries=2,
        )
        r1 = self.scheduling.execute_job(job.id, mcp_client=mock_client)
        self.assertEqual((r1.status, r1.retry_count), ("scheduled", 1))
        r2 = self.scheduling.execute_job(job.id, mcp_client=mock_client)
        self.assertEqual((r2.status, r2.retry_count), ("scheduled", 2))
        r3 = self.scheduling.execute_job(job.id, mcp_client=mock_client)
        self.assertEqual((r3.status, r3.retry_count), ("failed", 2))

    def test_partial_publishing_failure_across_platforms(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_blog.return_value = PublishResult(
            platform="WordPress",
            content_type="blog",
            status="published",
            is_simulated=False,
            external_id="42",
            external_url="https://example.com/42",
            message="Published to WordPress.",
        )
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn",
            content_type="social",
            status="failed",
            is_simulated=False,
            message="Invalid access token (HTTP 401).",
            error_type="ConnectorAuthError",
        )

        jobs = self.scheduling.schedule_campaign_posts(
            content_id="camp-partial",
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(minutes=5),
            blog_article=_sample_blog_payload(),
            social_posts=[_sample_social_payload("LinkedIn")],
        )
        for job in jobs:
            self.scheduling.execute_job(job.id, mcp_client=mock_client)

        summary = self.scheduling.get_content_publish_summary("camp-partial")
        self.assertEqual(summary["aggregate_status"], "partially_published")
        self.assertEqual(summary["platforms"]["WordPress"], "published")
        self.assertEqual(summary["platforms"]["LinkedIn"], "failed")

    # --- APScheduler Engine & Restart Reload Tests ---

    def test_apscheduler_executes_job_and_reloads_without_duplicates(self) -> None:
        mock_client = MagicMock()
        mock_client.publish_social_post.return_value = PublishResult(
            platform="LinkedIn (Simulated)",
            content_type="social",
            status="simulated",
            is_simulated=True,
            external_id="sim-aps-1",
            message="[SIMULATED] APScheduler run.",
        )

        # Persist a pending job while scheduler is stopped (simulating pre-restart DB state).
        due_soon = datetime.now(timezone.utc) + timedelta(milliseconds=150)
        job = self.scheduling.schedule_post(
            content_id="post-aps",
            content_type="social",
            platform="LinkedIn",
            content_payload=_sample_social_payload("LinkedIn"),
            approval_status="approved",
            scheduled_time=due_soon,
        )

        # Also persist a future job to test reload deduplication across restarts.
        future_job = self.scheduling.schedule_post(
            content_id="post-aps-future",
            content_type="social",
            platform="X",
            content_payload=_sample_social_payload("X"),
            approval_status="approved",
            scheduled_time=datetime.now(timezone.utc) + timedelta(hours=2),
        )

        engine1 = PublishingSchedulerEngine(self.scheduling, mcp_client=mock_client)
        self.assertFalse(engine1.is_running)  # Must never start on init/import
        loaded = engine1.start(reload_pending=True)
        try:
            self.assertEqual(loaded, 2)
            # Calling reload again must NOT duplicate already registered jobs.
            self.assertEqual(engine1.reload_pending_jobs(), 0)
            self.assertEqual(len(engine1.get_registered_job_ids()), 2)

            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                refreshed = self.scheduling.get_job(job.id)
                if refreshed.status == "simulated":
                    break
                time.sleep(0.05)

            self.assertEqual(self.scheduling.get_job(job.id).status, "simulated")
        finally:
            engine1.shutdown(wait=True)

        # Simulate restart: new engine reloads only the remaining pending job.
        engine2 = PublishingSchedulerEngine(self.scheduling, mcp_client=mock_client)
        try:
            reloaded = engine2.start(reload_pending=True)
            self.assertEqual(reloaded, 1)
            self.assertEqual(engine2.get_registered_job_ids(), [future_job.apscheduler_job_id])
        finally:
            engine2.shutdown(wait=True)

    # --- Analytics Tests ---

    def test_engagement_rate_calculation_and_validation(self) -> None:
        self.assertEqual(
            calculate_engagement_rate(likes=50, comments=10, shares=15, reach=1000, impressions=1500),
            7.5,
        )
        # Fallback to impressions when reach is 0
        self.assertEqual(
            calculate_engagement_rate(likes=20, comments=5, shares=5, reach=0, impressions=600),
            5.0,
        )
        self.assertEqual(
            calculate_engagement_rate(likes=0, comments=0, shares=0, reach=0, impressions=0),
            0.0,
        )
        with self.assertRaises(AnalyticsValidationError):
            calculate_engagement_rate(likes=-1, comments=0, shares=0, reach=100, impressions=100)

    def test_analytics_storage_historical_records_and_simulated_vs_real_labelling(self) -> None:
        t1 = datetime(2030, 1, 2, 10, 0, tzinfo=timezone.utc)
        t2 = datetime(2030, 1, 2, 16, 0, tzinfo=timezone.utc)

        # Collect simulated snapshots across two timestamps for historical tracking.
        snap1 = self.analytics.collect_and_record_metrics(
            content_id="camp-1-li",
            platform="LinkedIn",
            campaign_name="Dorm Glow Launch",
            external_id="sim-li-1",
        )
        self.assertTrue(snap1.is_simulated)
        self.assertEqual(snap1.data_source, "simulated_analytics")

        snap2 = self.analytics.record_metrics(
            content_id="camp-1-li",
            platform="LinkedIn",
            campaign_name="Dorm Glow Launch",
            likes=80,
            comments=15,
            shares=5,
            reach=1000,
            impressions=1400,
            is_simulated=True,
            data_source="simulated_analytics",
            collected_at=t2,
        )
        self.assertEqual(snap2.engagement_rate, 10.0)

        # Real connector plug-in simulation (verifies is_simulated=False preservation).
        class StubRealConnector(AnalyticsConnector):
            def fetch_metrics(
                self,
                *,
                content_id: str,
                platform: str,
                external_id: str | None = None,
            ) -> AnalyticsSnapshotPayload:
                return AnalyticsSnapshotPayload(
                    platform=platform,
                    content_id=content_id,
                    external_id=external_id,
                    likes=40,
                    comments=5,
                    shares=5,
                    reach=500,
                    impressions=700,
                    is_simulated=False,
                    data_source="wordpress_stats_api",
                    collected_at=t1,
                )

        real_metric = self.analytics.collect_and_record_metrics(
            content_id="camp-1-wp",
            platform="WordPress",
            campaign_name="Dorm Glow Launch",
            external_id="wp-42",
            connector=StubRealConnector(),
        )
        self.assertFalse(real_metric.is_simulated)
        self.assertEqual(real_metric.data_source, "wordpress_stats_api")
        self.assertEqual(real_metric.engagement_rate, 10.0)

        li_history = self.analytics.get_post_metrics("camp-1-li", platform="LinkedIn")
        self.assertEqual(len(li_history), 2)

        campaign_summary = self.analytics.get_campaign_summary("Dorm Glow Launch")
        self.assertEqual(campaign_summary["tracked_posts"], 2)
        self.assertEqual(campaign_summary["total_snapshots"], 3)
        self.assertTrue(campaign_summary["contains_simulated_data"])
        self.assertFalse(campaign_summary["all_simulated"])
        self.assertEqual(campaign_summary["platforms"]["LinkedIn"]["likes"], 80)
        self.assertEqual(campaign_summary["platforms"]["WordPress"]["likes"], 40)

        wp_summary = self.analytics.get_platform_summary("WordPress")
        self.assertFalse(wp_summary["contains_simulated_data"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
