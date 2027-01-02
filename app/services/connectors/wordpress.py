"""WordPress REST API publishing connector."""

from __future__ import annotations

import html
import os
from pathlib import Path
from typing import Any, Optional

import requests
from dotenv import load_dotenv

from app.services.connectors.base import (
    BlogPublisherConnector,
    ConnectorAPIError,
    ConnectorAuthError,
    ConnectorConfigurationError,
    PublishResult,
    PublishStatusResult,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _render_blog_html(article: dict[str, Any]) -> str:
    """Convert structured BlogArticle fields into clean, escaped HTML for WordPress."""
    parts: list[str] = []
    intro = str(article.get("introduction", "")).strip()
    if intro:
        parts.append(f"<p>{html.escape(intro)}</p>")

    for section in article.get("sections") or []:
        if not isinstance(section, dict):
            continue
        heading = str(section.get("heading", "")).strip()
        body = str(section.get("body", "")).strip()
        if heading:
            parts.append(f"<h2>{html.escape(heading)}</h2>")
        if body:
            parts.append(f"<p>{html.escape(body)}</p>")

    conclusion = str(article.get("conclusion", "")).strip()
    if conclusion:
        parts.append(f"<p>{html.escape(conclusion)}</p>")

    cta = str(article.get("call_to_action", "")).strip()
    if cta:
        parts.append(f"<p><strong>{html.escape(cta)}</strong></p>")

    return "\n".join(parts)


class WordPressConnector(BlogPublisherConnector):
    """Publishes blog articles to a WordPress site via the WP REST API v2."""

    platform_name = "WordPress"

    def __init__(
        self,
        site_url: Optional[str] = None,
        username: Optional[str] = None,
        app_password: Optional[str] = None,
        *,
        timeout_seconds: int = 30,
        session: Optional[requests.Session] = None,
    ) -> None:
        load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
        self.site_url = (site_url if site_url is not None else os.getenv("WORDPRESS_SITE_URL", "")).strip().rstrip("/")
        self.username = (username if username is not None else os.getenv("WORDPRESS_USERNAME", "")).strip()
        self._app_password = (
            app_password if app_password is not None else os.getenv("WORDPRESS_APP_PASSWORD", "")
        ).strip()
        self.timeout_seconds = timeout_seconds
        self._http = session or requests.Session()

        missing = []
        if not self.site_url:
            missing.append("WORDPRESS_SITE_URL")
        if not self.username:
            missing.append("WORDPRESS_USERNAME")
        if not self._app_password:
            missing.append("WORDPRESS_APP_PASSWORD")
        if missing:
            raise ConnectorConfigurationError(
                f"Missing WordPress configuration: {', '.join(missing)}."
            )
        if not self.site_url.startswith(("http://", "https://")):
            raise ConnectorConfigurationError(
                "WORDPRESS_SITE_URL must start with 'http://' or 'https://'."
            )

    def _posts_endpoint(self) -> str:
        return f"{self.site_url}/wp-json/wp/v2/posts"

    @staticmethod
    def _handle_error_response(response: requests.Response, action: str) -> None:
        if response.status_code in (401, 403):
            raise ConnectorAuthError(
                f"WordPress authentication failed during {action} (HTTP {response.status_code}). "
                "Verify WORDPRESS_USERNAME and WORDPRESS_APP_PASSWORD."
            )
        if response.status_code >= 400:
            raise ConnectorAPIError(
                f"WordPress API error during {action} (HTTP {response.status_code})."
            )

    def publish_blog(self, article: dict[str, Any]) -> PublishResult:
        """Create and publish a WordPress post via POST /wp-json/wp/v2/posts."""
        title = str(article.get("title", "")).strip()
        if not title:
            raise ConnectorAPIError("Blog article title cannot be empty.")

        content_html = _render_blog_html(article)
        if not content_html:
            raise ConnectorAPIError("Blog article body content cannot be empty.")

        payload: dict[str, Any] = {
            "title": title,
            "content": content_html,
            "status": "publish",
        }
        slug = str(article.get("slug", "")).strip()
        if slug:
            payload["slug"] = slug

        try:
            response = self._http.post(
                self._posts_endpoint(),
                auth=(self.username, self._app_password),
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise ConnectorAPIError(
                f"Network error communicating with WordPress ({type(exc).__name__})."
            ) from exc

        self._handle_error_response(response, "publish_blog")

        try:
            data = response.json()
        except ValueError as exc:
            raise ConnectorAPIError("WordPress returned invalid JSON response.") from exc

        post_id = data.get("id")
        post_url = data.get("link")
        if post_id is None:
            raise ConnectorAPIError(
                "WordPress response did not include a confirmed post 'id'."
            )

        return PublishResult(
            platform=self.platform_name,
            content_type="blog",
            status="published",
            is_simulated=False,
            external_id=str(post_id),
            external_url=str(post_url) if post_url else None,
            message=f"Published blog post to WordPress (id={post_id}).",
        )

    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        """Retrieve a WordPress post's status via GET /wp-json/wp/v2/posts/{id}."""
        clean_id = str(external_id).strip()
        if not clean_id:
            raise ConnectorAPIError("external_id is required to check WordPress publish status.")

        try:
            response = self._http.get(
                f"{self._posts_endpoint()}/{clean_id}",
                auth=(self.username, self._app_password),
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise ConnectorAPIError(
                f"Network error querying WordPress status ({type(exc).__name__})."
            ) from exc

        self._handle_error_response(response, "get_publish_status")

        try:
            data = response.json()
        except ValueError as exc:
            raise ConnectorAPIError("WordPress returned invalid JSON for status check.") from exc

        return PublishStatusResult(
            platform=self.platform_name,
            content_type="blog",
            external_id=clean_id,
            status=str(data.get("status", "unknown")),
            is_simulated=False,
            external_url=str(data["link"]) if data.get("link") else None,
            details=f"WordPress post {clean_id} status is '{data.get('status', 'unknown')}'.",
        )
