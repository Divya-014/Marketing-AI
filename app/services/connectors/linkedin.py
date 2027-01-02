"""LinkedIn Posts API publishing connector."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

import requests
from dotenv import load_dotenv

from app.services.connectors.base import (
    ConnectorAPIError,
    ConnectorAuthError,
    ConnectorConfigurationError,
    PublishResult,
    PublishStatusResult,
    SocialPublisherConnector,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
LINKEDIN_POSTS_URL = "https://api.linkedin.com/rest/posts"
DEFAULT_LINKEDIN_API_VERSION = "202610"


def _compose_linkedin_commentary(post: dict[str, Any]) -> str:
    """Combine post_text and hashtags cleanly while respecting LinkedIn's 3000-char ceiling."""
    text = str(post.get("post_text", "")).strip()
    hashtags = [str(tag).strip() for tag in (post.get("hashtags") or []) if str(tag).strip()]
    missing_tags = [tag for tag in hashtags if tag.lower() not in text.lower()]
    if missing_tags:
        candidate = f"{text}\n\n{' '.join(missing_tags)}"
        if len(candidate) <= 3000:
            return candidate
    return text


class LinkedInConnector(SocialPublisherConnector):
    """Publishes approved text posts via the LinkedIn REST Posts API."""

    platform_name = "LinkedIn"

    def __init__(
        self,
        access_token: Optional[str] = None,
        author_urn: Optional[str] = None,
        api_version: Optional[str] = None,
        *,
        timeout_seconds: int = 30,
        session: Optional[requests.Session] = None,
    ) -> None:
        load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
        self._access_token = (
            access_token if access_token is not None else os.getenv("LINKEDIN_ACCESS_TOKEN", "")
        ).strip()
        self.author_urn = (
            author_urn if author_urn is not None else os.getenv("LINKEDIN_AUTHOR_URN", "")
        ).strip()
        self.api_version = (
            api_version
            if api_version is not None
            else os.getenv("LINKEDIN_API_VERSION", DEFAULT_LINKEDIN_API_VERSION)
        ).strip() or DEFAULT_LINKEDIN_API_VERSION
        self.timeout_seconds = timeout_seconds
        self._http = session or requests.Session()

        missing = []
        if not self._access_token:
            missing.append("LINKEDIN_ACCESS_TOKEN")
        if not self.author_urn:
            missing.append("LINKEDIN_AUTHOR_URN")
        if missing:
            raise ConnectorConfigurationError(
                f"Missing LinkedIn configuration: {', '.join(missing)}."
            )
        if not self.author_urn.startswith("urn:li:"):
            raise ConnectorConfigurationError(
                "LINKEDIN_AUTHOR_URN must be a valid URN (e.g., 'urn:li:person:...' or 'urn:li:organization:...')."
            )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token}",
            "X-Restli-Protocol-Version": "2.0.0",
            "Linkedin-Version": self.api_version,
            "Content-Type": "application/json",
        }

    @staticmethod
    def _handle_error_response(response: requests.Response, action: str) -> None:
        if response.status_code in (401, 403):
            raise ConnectorAuthError(
                f"LinkedIn authentication/permission error during {action} "
                f"(HTTP {response.status_code}). Refresh LINKEDIN_ACCESS_TOKEN or check scopes."
            )
        if response.status_code == 429:
            raise ConnectorAPIError(
                f"LinkedIn rate limit exceeded during {action} (HTTP 429)."
            )
        if response.status_code >= 400:
            raise ConnectorAPIError(
                f"LinkedIn API error during {action} (HTTP {response.status_code})."
            )

    def publish_social_post(self, post: dict[str, Any]) -> PublishResult:
        """Publish a text post to LinkedIn via POST /rest/posts."""
        commentary = _compose_linkedin_commentary(post)
        if not commentary:
            raise ConnectorAPIError("LinkedIn post commentary cannot be empty.")
        if len(commentary) > 3000:
            raise ConnectorAPIError("LinkedIn post exceeds 3000-character limit.")

        payload = {
            "author": self.author_urn,
            "commentary": commentary,
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }

        try:
            response = self._http.post(
                LINKEDIN_POSTS_URL,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise ConnectorAPIError(
                f"Network error communicating with LinkedIn ({type(exc).__name__})."
            ) from exc

        self._handle_error_response(response, "publish_social_post")

        post_urn = response.headers.get("x-restli-id") or response.headers.get("X-RestLi-Id")
        if not post_urn and response.text.strip():
            try:
                body = response.json()
                post_urn = body.get("id")
            except ValueError:
                post_urn = None

        if not post_urn:
            raise ConnectorAPIError(
                "LinkedIn response did not return a confirmed post identifier ('x-restli-id')."
            )

        return PublishResult(
            platform=self.platform_name,
            content_type="social",
            status="published",
            is_simulated=False,
            external_id=str(post_urn),
            external_url=f"https://www.linkedin.com/feed/update/{post_urn}",
            message=f"Published social post to LinkedIn (id={post_urn}).",
        )

    def get_publish_status(self, external_id: str) -> PublishStatusResult:
        """Retrieve a LinkedIn post's lifecycle state via GET /rest/posts/{urn}."""
        clean_id = str(external_id).strip()
        if not clean_id:
            raise ConnectorAPIError("external_id is required to check LinkedIn publish status.")

        encoded_urn = quote(clean_id, safe="")
        try:
            response = self._http.get(
                f"{LINKEDIN_POSTS_URL}/{encoded_urn}",
                headers=self._headers(),
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise ConnectorAPIError(
                f"Network error querying LinkedIn status ({type(exc).__name__})."
            ) from exc

        self._handle_error_response(response, "get_publish_status")

        try:
            data = response.json()
        except ValueError as exc:
            raise ConnectorAPIError("LinkedIn returned invalid JSON for status check.") from exc

        lifecycle_state = str(data.get("lifecycleState", "unknown"))
        return PublishStatusResult(
            platform=self.platform_name,
            content_type="social",
            external_id=clean_id,
            status=lifecycle_state,
            is_simulated=False,
            external_url=f"https://www.linkedin.com/feed/update/{clean_id}",
            details=f"LinkedIn post {clean_id} lifecycleState is '{lifecycle_state}'.",
        )
