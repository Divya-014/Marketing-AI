"""Unit tests for MCP connectors, server tool validation, and Streamable HTTP client errors."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.connectors.base import (  # noqa: E402
    ConnectorAPIError,
    ConnectorAuthError,
    ConnectorConfigurationError,
)
from app.services.connectors.linkedin import LinkedInConnector  # noqa: E402
from app.services.connectors.wordpress import WordPressConnector  # noqa: E402
from app.tools.mcp_client import (  # noqa: E402
    MCPClientError,
    MCPPublishingClient,
    _extract_tool_payload,
    resolve_mcp_server_url,
)
from app.tools.mcp_publishing_server import (  # noqa: E402
    get_publish_status,
    publish_blog,
    publish_social_post,
)


def _sample_blog() -> dict[str, Any]:
    return {
        "title": "Simple Organic Skincare for Busy College Mornings",
        "introduction": "Start your semester with a gentle, clean beauty routine.",
        "sections": [
            {
                "heading": "Why Clean Botanicals Matter",
                "body": "Cold-pressed oils nourish without harsh synthetic fillers.",
            }
        ],
        "conclusion": "Keep skincare simple, plastic-free, and consistent.",
        "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
        "suggested_keywords": ["organic skincare", "clean beauty"],
    }


def _sample_social(platform: str = "LinkedIn") -> dict[str, Any]:
    return {
        "platform": platform,
        "post_text": "Clean beauty for busy campus mornings with our Dorm-Ready Mini Glow Starter Kit.",
        "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
        "call_to_action": "Shop the starter kit today.",
    }


class TestMCPConnectorsAndTools(unittest.TestCase):
    """Verify mock/real publishing connectors, MCP tool validation, and client error handling."""

    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory()
        self._sim_db = Path(self._temp_dir.name) / "sim_publishes.db"
        self._prev_mode = os.environ.get("CONNECTOR_MODE")
        self._prev_sim_db = os.environ.get("SIMULATED_PUBLISH_DB_PATH")
        os.environ["CONNECTOR_MODE"] = "mock"
        os.environ["SIMULATED_PUBLISH_DB_PATH"] = str(self._sim_db)

    def tearDown(self) -> None:
        if self._prev_mode is None:
            os.environ.pop("CONNECTOR_MODE", None)
        else:
            os.environ["CONNECTOR_MODE"] = self._prev_mode

        if self._prev_sim_db is None:
            os.environ.pop("SIMULATED_PUBLISH_DB_PATH", None)
        else:
            os.environ["SIMULATED_PUBLISH_DB_PATH"] = self._prev_sim_db
        self._temp_dir.cleanup()

    def test_mcp_tool_handlers_mock_publish_and_status(self) -> None:
        blog = _sample_blog()
        blog_res = publish_blog(
            title=blog["title"],
            introduction=blog["introduction"],
            sections=blog["sections"],
            conclusion=blog["conclusion"],
            call_to_action=blog["call_to_action"],
            slug="college-organic-skincare",
            keywords=blog["suggested_keywords"],
        )
        self.assertEqual(blog_res["status"], "simulated")
        self.assertTrue(blog_res["is_simulated"])
        self.assertIsNotNone(blog_res["external_id"])

        social = _sample_social("LinkedIn")
        social_res = publish_social_post(
            platform=social["platform"],
            post_text=social["post_text"],
            hashtags=social["hashtags"],
            call_to_action=social["call_to_action"],
        )
        self.assertEqual(social_res["status"], "simulated")
        self.assertTrue(social_res["is_simulated"])
        self.assertIsNotNone(social_res["external_id"])

        blog_status = get_publish_status(
            platform=blog_res["platform"],
            external_id=blog_res["external_id"],
            content_type="blog",
        )
        self.assertEqual(blog_status["status"], "simulated")
        self.assertTrue(blog_status["is_simulated"])

        social_status = get_publish_status(
            platform="LinkedIn",
            external_id=social_res["external_id"],
            content_type="social",
        )
        self.assertEqual(social_status["status"], "simulated")
        self.assertTrue(social_status["is_simulated"])

        invalid_blog = publish_blog(
            title="",
            introduction="",
            sections=[],
            conclusion="",
            call_to_action="",
        )
        self.assertEqual(invalid_blog["status"], "failed")
        self.assertEqual(invalid_blog["error_type"], "ValidationError")

    def test_streamable_http_url_resolution_and_error_handling(self) -> None:
        self.assertEqual(
            resolve_mcp_server_url("http://127.0.0.1:8001/mcp"),
            "http://127.0.0.1:8001/mcp",
        )

        # Verify payload extraction and error handling without opening an asyncio socketpair.
        err_result = MagicMock(isError=True, content=[MagicMock(text="Server failure")])
        with self.assertRaises(MCPClientError):
            _extract_tool_payload(err_result)

        bad_json_result = MagicMock(isError=False, structuredContent=None, content=[MagicMock(text="{bad")])
        with self.assertRaises(MCPClientError):
            _extract_tool_payload(bad_json_result)

        structured_ok = MagicMock(
            isError=False,
            structuredContent={"platform": "WordPress", "status": "simulated"},
        )
        self.assertEqual(_extract_tool_payload(structured_ok)["status"], "simulated")

        def _close_and_raise(exc: Exception):
            def _runner(coro: Any) -> Any:
                coro.close()
                raise exc

            return _runner

        client = MCPPublishingClient(
            server_url="http://127.0.0.1:8001/mcp",
            timeout_seconds=2.0,
        )
        with patch(
            "app.tools.mcp_client._run_async",
            side_effect=_close_and_raise(MCPClientError("ConnectionRefusedError: Connection refused")),
        ):
            with self.assertRaises(MCPClientError):
                client.list_tools()

        with patch(
            "app.tools.mcp_client._run_async",
            side_effect=_close_and_raise(TimeoutError("Timed out")),
        ):
            with self.assertRaises(TimeoutError):
                client.get_publish_status("LinkedIn", "urn:li:share:1")

    def test_real_connectors_missing_creds_auth_api_failure_and_success(self) -> None:
        with self.assertRaises(ConnectorConfigurationError):
            WordPressConnector(site_url="", username="u", app_password="p")
        with self.assertRaises(ConnectorConfigurationError):
            LinkedInConnector(access_token="", author_urn="urn:li:person:123")

        mock_session = MagicMock(spec=requests.Session)
        mock_session.post.return_value = MagicMock(status_code=401)
        wp = WordPressConnector(
            site_url="https://example.com",
            username="editor",
            app_password="secret",
            session=mock_session,
        )
        with self.assertRaises(ConnectorAuthError):
            wp.publish_blog(_sample_blog())

        mock_session.post.return_value = MagicMock(
            status_code=201,
            json=lambda: {"id": 42, "link": "https://example.com/blog/skincare"},
        )
        wp_ok = wp.publish_blog(_sample_blog())
        self.assertEqual(wp_ok.status, "published")
        self.assertFalse(wp_ok.is_simulated)
        self.assertEqual(wp_ok.external_id, "42")
        self.assertEqual(wp_ok.external_url, "https://example.com/blog/skincare")

        mock_session.post.return_value = MagicMock(status_code=429)
        li = LinkedInConnector(
            access_token="tok",
            author_urn="urn:li:person:123",
            session=mock_session,
        )
        with self.assertRaises(ConnectorAPIError):
            li.publish_social_post(_sample_social())

        mock_session.post.return_value = MagicMock(
            status_code=201,
            headers={"x-restli-id": "urn:li:share:98765"},
            text="",
        )
        li_ok = li.publish_social_post(_sample_social())
        self.assertEqual(li_ok.status, "published")
        self.assertFalse(li_ok.is_simulated)
        self.assertEqual(li_ok.external_id, "urn:li:share:98765")


if __name__ == "__main__":
    unittest.main(verbosity=2)
