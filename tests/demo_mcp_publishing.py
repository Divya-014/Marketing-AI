"""Local demonstration script for testing MCPPublishingClient against Streamable HTTP."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.tools.mcp_client import MCPClientError, MCPPublishingClient  # noqa: E402


def main() -> int:
    """Discover tools and invoke mock publishing tools via Streamable HTTP MCP."""
    parser = argparse.ArgumentParser(description="Test MCP Publishing Client (Streamable HTTP)")
    parser.add_argument(
        "--server-url",
        default=None,
        help="Streamable HTTP MCP endpoint URL (default: MCP_SERVER_URL or http://127.0.0.1:8001/mcp)",
    )
    args = parser.parse_args()

    client = MCPPublishingClient(
        server_url=args.server_url,
        timeout_seconds=10.0,
    )

    try:
        print(f"Connecting via Streamable HTTP ({client.server_url})...")
        tools = client.list_tools()
        print("Discovered MCP Tools:", [t["name"] for t in tools])

        blog_res = client.publish_blog(
            {
                "title": "Simple Organic Skincare for College Dorms",
                "introduction": "Start your morning with gentle botanicals.",
                "sections": [
                    {"heading": "Clean Routine", "body": "Three simple steps for busy mornings."}
                ],
                "conclusion": "Keep skincare transparent and plastic-free.",
                "call_to_action": "Shop the Dorm-Ready Mini Glow Starter Kit today.",
                "suggested_keywords": ["organic skincare", "clean beauty"],
            },
            slug="simple-organic-skincare-college-dorms",
        )
        print("\nBlog Publish Result:")
        print(json.dumps(blog_res.model_dump(), indent=2))

        social_res = client.publish_social_post(
            {
                "platform": "LinkedIn",
                "post_text": "Clean beauty for busy campus mornings with our Dorm-Ready Mini Glow Starter Kit.",
                "hashtags": ["#OrganicSkincare", "#CleanBeauty"],
                "call_to_action": "Shop the starter kit today.",
            }
        )
        print("\nSocial Publish Result:")
        print(json.dumps(social_res.model_dump(), indent=2))

        if blog_res.external_id:
            status_res = client.get_publish_status(
                blog_res.platform,
                blog_res.external_id,
                content_type="blog",
            )
            print("\nBlog Status Check:")
            print(json.dumps(status_res.model_dump(), indent=2))

        return 0
    except MCPClientError as exc:
        print(f"[MCP Client Error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
