"""MCP client connecting to the publishing server via official Streamable HTTP transport."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Coroutine, Optional, TypeVar

from dotenv import load_dotenv
from mcp import ClientSession
from mcp.client.streamable_http import (
    create_mcp_http_client,
    httpx2,
    streamable_http_client,
)

from app.services.connectors.base import PublishResult, PublishStatusResult

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MCP_SERVER_URL = "http://127.0.0.1:8001/mcp"
T = TypeVar("T")


class MCPClientError(Exception):
    """Raised when connecting to or communicating with the MCP Streamable HTTP server fails."""


def resolve_mcp_server_url(server_url: Optional[str] = None) -> str:
    """Resolve the Streamable HTTP MCP server URL from argument or environment."""
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
    if server_url is not None and server_url.strip():
        return server_url.strip()

    explicit_url = os.getenv("MCP_SERVER_URL", "").strip()
    if explicit_url:
        return explicit_url

    host = os.getenv("MCP_SERVER_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = os.getenv("MCP_SERVER_PORT", "8001").strip() or "8001"
    path = os.getenv("MCP_STREAMABLE_HTTP_PATH", "/mcp").strip() or "/mcp"
    if not path.startswith("/"):
        path = f"/{path}"
    return f"http://{host}:{port}{path}"


def _run_async(coro: Coroutine[Any, Any, T]) -> T:
    """Execute an async MCP coroutine cleanly from synchronous callers."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


def _extract_tool_payload(call_result: Any) -> dict[str, Any]:
    """Decode structuredContent or JSON text from an MCP CallToolResult."""
    if getattr(call_result, "isError", False):
        text_parts = [
            getattr(block, "text", str(block))
            for block in (getattr(call_result, "content", None) or [])
        ]
        raise MCPClientError(f"MCP tool returned error: {' '.join(text_parts) or 'Unknown error'}")

    structured = getattr(call_result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured

    for block in getattr(call_result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError as exc:
                raise MCPClientError(f"MCP tool returned non-JSON text: {text!r}") from exc

    raise MCPClientError("MCP tool returned no structured payload or JSON text.")


class MCPPublishingClient:
    """Discovers and invokes publishing tools on an MCP server over Streamable HTTP."""

    def __init__(
        self,
        *,
        server_url: Optional[str] = None,
        timeout_seconds: float = 10.0,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        self.server_url = resolve_mcp_server_url(server_url)
        self.timeout_seconds = float(timeout_seconds)
        self.headers = dict(headers or {})

    def _create_http_client(self) -> httpx2.AsyncClient:
        timeout = httpx2.Timeout(self.timeout_seconds, read=self.timeout_seconds)
        return create_mcp_http_client(
            headers=self.headers or None,
            timeout=timeout,
        )

    @asynccontextmanager
    async def _open_session(self) -> AsyncGenerator[ClientSession, None]:
        """Open an initialized MCP ClientSession over Streamable HTTP."""
        async with self._create_http_client() as http_client:
            async with streamable_http_client(
                self.server_url,
                http_client=http_client,
            ) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session

    async def list_tools_async(self) -> list[dict[str, Any]]:
        """Connect over Streamable HTTP, initialize MCP, and discover available tools."""
        try:
            async def _run() -> list[dict[str, Any]]:
                async with self._open_session() as session:
                    response = await session.list_tools()
                    return [
                        {
                            "name": tool.name,
                            "description": tool.description or "",
                            "input_schema": getattr(tool, "inputSchema", None),
                        }
                        for tool in response.tools
                    ]

            return await asyncio.wait_for(_run(), timeout=self.timeout_seconds)
        except Exception as exc:
            raise MCPClientError(
                f"Failed to discover MCP tools at {self.server_url}: {type(exc).__name__}: {exc}"
            ) from exc

    def list_tools(self) -> list[dict[str, Any]]:
        """Synchronously discover available tools from the MCP server."""
        return _run_async(self.list_tools_async())

    async def publish_blog_async(
        self,
        blog_article: dict[str, Any],
        *,
        slug: str = "",
    ) -> PublishResult:
        """Invoke the MCP `publish_blog` tool for an approved blog article."""
        args = {
            "title": str(blog_article.get("title", "")),
            "introduction": str(blog_article.get("introduction", "")),
            "sections": list(blog_article.get("sections") or []),
            "conclusion": str(blog_article.get("conclusion", "")),
            "call_to_action": str(blog_article.get("call_to_action", "")),
            "slug": slug,
            "keywords": list(blog_article.get("suggested_keywords") or []),
        }
        return await self._invoke_single_publish("publish_blog", args, "WordPress", "blog")

    def publish_blog(self, blog_article: dict[str, Any], *, slug: str = "") -> PublishResult:
        """Synchronously invoke the MCP `publish_blog` tool."""
        return _run_async(self.publish_blog_async(blog_article, slug=slug))

    async def publish_social_post_async(self, social_post: dict[str, Any]) -> PublishResult:
        """Invoke the MCP `publish_social_post` tool for an approved social post."""
        platform = str(social_post.get("platform", "Social"))
        args = {
            "platform": platform,
            "post_text": str(social_post.get("post_text", "")),
            "hashtags": list(social_post.get("hashtags") or []),
            "call_to_action": str(social_post.get("call_to_action", "")),
        }
        return await self._invoke_single_publish("publish_social_post", args, platform, "social")

    def publish_social_post(self, social_post: dict[str, Any]) -> PublishResult:
        """Synchronously invoke the MCP `publish_social_post` tool."""
        return _run_async(self.publish_social_post_async(social_post))

    async def get_publish_status_async(
        self,
        platform: str,
        external_id: str,
        content_type: str = "social",
    ) -> PublishStatusResult:
        """Invoke the MCP `get_publish_status` tool."""
        try:
            async def _run() -> PublishStatusResult:
                async with self._open_session() as session:
                    result = await session.call_tool(
                        "get_publish_status",
                        arguments={
                            "platform": platform,
                            "external_id": external_id,
                            "content_type": content_type,
                        },
                    )
                    payload = _extract_tool_payload(result)
                    return PublishStatusResult.model_validate(payload)

            return await asyncio.wait_for(_run(), timeout=self.timeout_seconds)
        except MCPClientError:
            raise
        except Exception as exc:
            raise MCPClientError(
                f"Failed to check publish status via MCP at {self.server_url}: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

    def get_publish_status(
        self,
        platform: str,
        external_id: str,
        content_type: str = "social",
    ) -> PublishStatusResult:
        """Synchronously check publish status via MCP."""
        return _run_async(self.get_publish_status_async(platform, external_id, content_type))

    async def _invoke_single_publish(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        platform_label: str,
        content_type: str,
    ) -> PublishResult:
        try:
            async def _run() -> PublishResult:
                async with self._open_session() as session:
                    tools_resp = await session.list_tools()
                    available = {tool.name for tool in tools_resp.tools}
                    if tool_name not in available:
                        raise MCPClientError(
                            f"Required MCP tool '{tool_name}' was not advertised by server."
                        )
                    raw_result = await session.call_tool(tool_name, arguments=arguments)
                    payload = _extract_tool_payload(raw_result)
                    return PublishResult.model_validate(payload)

            return await asyncio.wait_for(_run(), timeout=self.timeout_seconds)
        except Exception as exc:
            return PublishResult(
                platform=platform_label,
                content_type=content_type,  # type: ignore[arg-type]
                status="failed",
                is_simulated=False,
                message=f"MCP invocation error for '{tool_name}': {type(exc).__name__}: {exc}",
                error_type=type(exc).__name__,
            )

    async def publish_campaign_assets_async(
        self,
        *,
        blog_article: Optional[dict[str, Any]],
        social_posts: list[dict[str, Any]],
        blog_slug: str = "",
    ) -> dict[str, Any]:
        """Discover tools once and publish blog + social posts in one Streamable HTTP session."""
        blog_result: Optional[dict[str, Any]] = None
        social_results: dict[str, dict[str, Any]] = {}
        discovered_tools: list[str] = []

        try:
            async def _run() -> dict[str, Any]:
                nonlocal blog_result, discovered_tools
                async with self._open_session() as session:
                    tools_resp = await session.list_tools()
                    discovered_tools = [t.name for t in tools_resp.tools]
                    available = set(discovered_tools)

                    if blog_article is not None:
                        if "publish_blog" not in available:
                            blog_result = PublishResult(
                                platform="WordPress",
                                content_type="blog",
                                status="failed",
                                is_simulated=False,
                                message="MCP tool 'publish_blog' not available on server.",
                                error_type="MCPClientError",
                            ).model_dump()
                        else:
                            try:
                                raw_blog = await session.call_tool(
                                    "publish_blog",
                                    arguments={
                                        "title": str(blog_article.get("title", "")),
                                        "introduction": str(blog_article.get("introduction", "")),
                                        "sections": list(blog_article.get("sections") or []),
                                        "conclusion": str(blog_article.get("conclusion", "")),
                                        "call_to_action": str(blog_article.get("call_to_action", "")),
                                        "slug": blog_slug,
                                        "keywords": list(
                                            blog_article.get("suggested_keywords") or []
                                        ),
                                    },
                                )
                                blog_result = PublishResult.model_validate(
                                    _extract_tool_payload(raw_blog)
                                ).model_dump()
                            except Exception as exc:
                                blog_result = PublishResult(
                                    platform="WordPress",
                                    content_type="blog",
                                    status="failed",
                                    is_simulated=False,
                                    message=f"Blog publish tool call failed: {exc}",
                                    error_type=type(exc).__name__,
                                ).model_dump()

                    for post in social_posts:
                        platform = str(post.get("platform", "Social"))
                        if "publish_social_post" not in available:
                            social_results[platform] = PublishResult(
                                platform=platform,
                                content_type="social",
                                status="failed",
                                is_simulated=False,
                                message="MCP tool 'publish_social_post' not available on server.",
                                error_type="MCPClientError",
                            ).model_dump()
                            continue
                        try:
                            raw_social = await session.call_tool(
                                "publish_social_post",
                                arguments={
                                    "platform": platform,
                                    "post_text": str(post.get("post_text", "")),
                                    "hashtags": list(post.get("hashtags") or []),
                                    "call_to_action": str(post.get("call_to_action", "")),
                                },
                            )
                            social_results[platform] = PublishResult.model_validate(
                                _extract_tool_payload(raw_social)
                            ).model_dump()
                        except Exception as exc:
                            social_results[platform] = PublishResult(
                                platform=platform,
                                content_type="social",
                                status="failed",
                                is_simulated=False,
                                message=f"{platform} publish tool call failed: {exc}",
                                error_type=type(exc).__name__,
                            ).model_dump()

                return {
                    "discovered_tools": discovered_tools,
                    "blog": blog_result,
                    "social": social_results,
                }

            return await asyncio.wait_for(_run(), timeout=self.timeout_seconds * 3)
        except Exception as exc:
            raise MCPClientError(
                f"Failed to connect to MCP publishing server at {self.server_url}: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

    def publish_campaign_assets(
        self,
        *,
        blog_article: Optional[dict[str, Any]],
        social_posts: list[dict[str, Any]],
        blog_slug: str = "",
    ) -> dict[str, Any]:
        """Synchronously publish approved campaign assets over a single Streamable HTTP session."""
        return _run_async(
            self.publish_campaign_assets_async(
                blog_article=blog_article,
                social_posts=social_posts,
                blog_slug=blog_slug,
            )
        )
