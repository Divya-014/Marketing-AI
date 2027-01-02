"""Streamable HTTP integration test against a live local MCPPublishingServer (run outside sandbox)."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.tools.mcp_client import MCPClientError, MCPPublishingClient  # noqa: E402
from app.tools.mcp_publishing_server import (  # noqa: E402
    ManagedStreamableHTTPServer,
    find_free_port,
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


def _sample_social() -> dict[str, Any]:
    return {
        "platform": "LinkedIn",
        "post_text": "Clean beauty for busy campus mornings with our Dorm-Ready Mini Glow Starter Kit.",
        "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
        "call_to_action": "Shop the starter kit today.",
    }


class TestMCPStreamableHTTPIntegration(unittest.TestCase):
    """Live TCP Streamable HTTP integration tests against the local MCP server."""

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

    def test_live_streamable_http_server_discovery_tools_and_shutdown(self) -> None:
        with ManagedStreamableHTTPServer(host="127.0.0.1", startup_timeout=10.0) as server:
            client = MCPPublishingClient(server_url=server.url, timeout_seconds=10.0)

            tools = client.list_tools()
            tool_names = [t["name"] for t in tools]
            self.assertEqual(
                set(tool_names),
                {"publish_blog", "publish_social_post", "get_publish_status"},
            )

            blog_res = client.publish_blog(_sample_blog(), slug="college-organic-skincare")
            self.assertEqual(blog_res.status, "simulated")
            self.assertTrue(blog_res.is_simulated)
            self.assertIsNotNone(blog_res.external_id)

            social_res = client.publish_social_post(_sample_social())
            self.assertEqual(social_res.status, "simulated")
            self.assertTrue(social_res.is_simulated)
            self.assertIsNotNone(social_res.external_id)

            blog_status = client.get_publish_status(
                blog_res.platform,
                blog_res.external_id or "",
                content_type="blog",
            )
            self.assertEqual(blog_status.status, "simulated")
            self.assertTrue(blog_status.is_simulated)

            social_status = client.get_publish_status(
                "LinkedIn",
                social_res.external_id or "",
                content_type="social",
            )
            self.assertEqual(social_status.status, "simulated")
            self.assertTrue(social_status.is_simulated)

        closed_client = MCPPublishingClient(server_url=server.url, timeout_seconds=2.0)
        with self.assertRaises(MCPClientError):
            closed_client.list_tools()

    def test_live_connection_failure_on_unused_port(self) -> None:
        unused_port = find_free_port("127.0.0.1")
        client = MCPPublishingClient(
            server_url=f"http://127.0.0.1:{unused_port}/mcp",
            timeout_seconds=2.0,
        )
        with self.assertRaises(MCPClientError):
            client.list_tools()


if __name__ == "__main__":
    unittest.main(verbosity=2)
