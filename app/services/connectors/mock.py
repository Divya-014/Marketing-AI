"""Clearly labeled simulated publishing connectors for local dev and testing."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path
from typing import Any, Optional

from app.services.connectors.base import (
    BlogPublisherConnector,
    ConnectorAPIError,
    PublishResult,
    PublishStatusResult,
    SocialPublisherConnector,
    utc_now_iso,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SIMULATED_DB_PATH = PROJECT_ROOT / "data" / "simulated_publishes.db"


class _SimulatedStatusStore:
    """Lightweight SQLite store so simulated statuses persist across MCP server calls."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = str(db_path) if db_path is not None else str(DEFAULT_SIMULATED_DB_PATH)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: Optional[sqlite3.Connection] = None
        if self.db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._ensure_table(self._memory_conn)
        else:
            with sqlite3.connect(self.db_path, check_same_thread=False) as conn:
                self._ensure_table(conn)

    @staticmethod
    def _ensure_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS simulated_publishes (
                external_id TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                content_type TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()

    def record(self, external_id: str, platform: str, content_type: str, summary: str) -> None:
        if self._memory_conn is not None:
            self._memory_conn.execute(
                "INSERT OR REPLACE INTO simulated_publishes VALUES (?, ?, ?, ?, ?, ?)",
                (external_id, platform, content_type, "simulated", summary, utc_now_iso()),
            )
            self._memory_conn.commit()
            return
        with sqlite3.connect(self.db_path, check_same_thread=False) as conn:
            self._ensure_table(conn)
            conn.execute(
                "INSERT OR REPLACE INTO simulated_publishes VALUES (?, ?, ?, ?, ?, ?)",
                (external_id, platform, content_type, "simulated", summary, utc_now_iso()),
            )
            conn.commit()

    def fetch(self, external_id: str) -> Optional[tuple[str, str, str, str, str]]:
        if self._memory_conn is not None:
            cur = self._memory_conn.execute(
                "SELECT external_id, platform, content_type, status, summary "
                "FROM simulated_publishes WHERE external_id = ?",
                (external_id,),
            )
            return cur.fetchone()
        with sqlite3.connect(self.db_path, check_same_thread=False) as conn:
            self._ensure_table(conn)
            cur = conn.execute(
                "SELECT external_id, platform, content_type, status, summary "
                "FROM simulated_publishes WHERE external_id = ?",
                (external_id,),
            )
            return cur.fetchone()


class MockBlogPublisherConnector(BlogPublisherConnector):
    """Simulated blog publisher returning clearly flagged mock results (never real WordPress)."""

    def __init__(
        self,
        platform_name: str = "WordPress (Simulated)",
        *,
        status_db_path: Optional[Path | str] = None,
    ) -> None:
        self.platform_name = platform_name
        self._store = _SimulatedStatusStore(db_path=status_db_path)

    def publish_blog(self, article: dict[str, Any]) -> PublishResult:
        title = str(article.get("title", "")).strip()
        if not title:
            raise ConnectorAPIError("Simulated blog publisher requires a non-empty title.")

        sim_id = f"sim-blog-{uuid.uuid4().hex[:10]}"
        self._store.record(sim_id, self.platform_name, "blog", f"Simulated blog draft: {title}")
        return PublishResult(
            platform=self.platform_name,
            content_type="blog",
            status="simulated",
            is_simulated=True,
            external_id=sim_id,
            external_url=None,
            message=(
                f"[SIMULATED] Recorded blog '{title}' locally (id={sim_id}). "
                "Not published to a real WordPress site."
            ),
        )

    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        row = self._store.fetch(external_id.strip())
        if row is None:
            raise ConnectorAPIError(f"Simulated blog record '{external_id}' was not found.")
        return PublishStatusResult(
            platform=row[1],
            content_type="blog",
            external_id=row[0],
            status="simulated",
            is_simulated=True,
            external_url=None,
            details=f"[SIMULATED] {row[4]} (never sent to live CMS).",
        )


class MockSocialPublisherConnector(SocialPublisherConnector):
    """Simulated social media publisher returning clearly flagged mock results."""

    def __init__(
        self,
        platform_name: str = "LinkedIn",
        *,
        status_db_path: Optional[Path | str] = None,
    ) -> None:
        self.platform_name = f"{platform_name} (Simulated)"
        self._raw_platform = platform_name
        self._store = _SimulatedStatusStore(db_path=status_db_path)

    def publish_social_post(self, post: dict[str, Any]) -> PublishResult:
        text = str(post.get("post_text", "")).strip()
        if not text:
            raise ConnectorAPIError("Simulated social publisher requires non-empty post_text.")

        sim_id = f"sim-{self._raw_platform.lower()}-{uuid.uuid4().hex[:10]}"
        preview = text[:80] + ("..." if len(text) > 80 else "")
        self._store.record(sim_id, self.platform_name, "social", f"Simulated post: {preview}")
        return PublishResult(
            platform=self.platform_name,
            content_type="social",
            status="simulated",
            is_simulated=True,
            external_id=sim_id,
            external_url=None,
            message=(
                f"[SIMULATED] Recorded {self._raw_platform} post locally (id={sim_id}). "
                f"Not published to live {self._raw_platform}."
            ),
        )

    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        row = self._store.fetch(external_id.strip())
        if row is None:
            raise ConnectorAPIError(f"Simulated social record '{external_id}' was not found.")
        return PublishStatusResult(
            platform=row[1],
            content_type="social",
            external_id=row[0],
            status="simulated",
            is_simulated=True,
            external_url=None,
            details=f"[SIMULATED] {row[4]} (never sent to live {self._raw_platform}).",
        )
