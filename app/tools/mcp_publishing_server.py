"""Official MCP publishing server over Streamable HTTP transport."""

from __future__ import annotations

import argparse
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Literal, Optional

import uvicorn
from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field, ValidationError

from app.services.connectors.base import (
    ConnectorError,
    PublishResult,
    PublishStatusResult,
)
from app.services.connectors.factory import (
    get_blog_connector,
    get_connector_mode,
    get_social_connector,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8001
DEFAULT_MCP_PATH = "/mcp"

mcp = MCPServer(
    name="MarketingAI Publishing Server",
    instructions=(
        "Publishes human-approved blog articles and social media posts through configured "
        "WordPress, LinkedIn, or clearly labeled simulated connectors."
    ),
)


class _PublishBlogInput(BaseModel):
    title: str = Field(..., min_length=1)
    introduction: str = Field(..., min_length=1)
    sections: list[dict[str, str]] = Field(..., min_length=1)
    conclusion: str = Field(..., min_length=1)
    call_to_action: str = Field(..., min_length=1)
    slug: str = ""
    keywords: list[str] = Field(default_factory=list)


class _PublishSocialInput(BaseModel):
    platform: str = Field(..., min_length=1)
    post_text: str = Field(..., min_length=1)
    hashtags: list[str] = Field(default_factory=list)
    call_to_action: str = ""


class _GetPublishStatusInput(BaseModel):
    platform: str = Field(..., min_length=1)
    external_id: str = Field(..., min_length=1)
    content_type: Literal["blog", "social"] = "social"


def _simulated_db_path() -> Optional[str]:
    val = os.getenv("SIMULATED_PUBLISH_DB_PATH", "").strip()
    return val or None


@mcp.tool(structured_output=True)
def publish_blog(
    title: str,
    introduction: str,
    sections: list[dict[str, str]],
    conclusion: str,
    call_to_action: str,
    slug: str = "",
    keywords: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Publish a validated blog article via the configured CMS connector (WordPress or Mock)."""
    try:
        validated = _PublishBlogInput(
            title=title,
            introduction=introduction,
            sections=sections,
            conclusion=conclusion,
            call_to_action=call_to_action,
            slug=slug,
            keywords=keywords or [],
        )
    except ValidationError as exc:
        return PublishResult(
            platform="WordPress",
            content_type="blog",
            status="failed",
            is_simulated=False,
            message=f"Invalid blog publish payload: {exc}",
            error_type="ValidationError",
        ).model_dump()

    try:
        mode = get_connector_mode()
        connector = get_blog_connector(mode=mode, status_db_path=_simulated_db_path())
        result = connector.publish_blog(validated.model_dump())
        return result.model_dump()
    except ConnectorError as exc:
        is_sim = os.getenv("CONNECTOR_MODE", "mock").strip().lower() == "mock"
        return PublishResult(
            platform="WordPress (Simulated)" if is_sim else "WordPress",
            content_type="blog",
            status="failed",
            is_simulated=is_sim,
            message=str(exc),
            error_type=type(exc).__name__,
        ).model_dump()
    except Exception as exc:
        return PublishResult(
            platform="WordPress",
            content_type="blog",
            status="failed",
            is_simulated=False,
            message=f"Unexpected blog publish failure: {exc}",
            error_type=type(exc).__name__,
        ).model_dump()


@mcp.tool(structured_output=True)
def publish_social_post(
    platform: str,
    post_text: str,
    hashtags: Optional[list[str]] = None,
    call_to_action: str = "",
) -> dict[str, Any]:
    """Publish a validated social media post via the configured connector (LinkedIn or Mock)."""
    try:
        validated = _PublishSocialInput(
            platform=platform,
            post_text=post_text,
            hashtags=hashtags or [],
            call_to_action=call_to_action,
        )
    except ValidationError as exc:
        return PublishResult(
            platform=platform or "Social",
            content_type="social",
            status="failed",
            is_simulated=False,
            message=f"Invalid social publish payload: {exc}",
            error_type="ValidationError",
        ).model_dump()

    try:
        mode = get_connector_mode()
        connector = get_social_connector(
            validated.platform,
            mode=mode,
            status_db_path=_simulated_db_path(),
        )
        result = connector.publish_social_post(validated.model_dump())
        return result.model_dump()
    except ConnectorError as exc:
        is_sim = os.getenv("CONNECTOR_MODE", "mock").strip().lower() == "mock"
        return PublishResult(
            platform=f"{validated.platform} (Simulated)" if is_sim else validated.platform,
            content_type="social",
            status="failed",
            is_simulated=is_sim,
            message=str(exc),
            error_type=type(exc).__name__,
        ).model_dump()
    except Exception as exc:
        return PublishResult(
            platform=validated.platform,
            content_type="social",
            status="failed",
            is_simulated=False,
            message=f"Unexpected social publish failure: {exc}",
            error_type=type(exc).__name__,
        ).model_dump()


@mcp.tool(structured_output=True)
def get_publish_status(
    platform: str,
    external_id: str,
    content_type: str = "social",
) -> dict[str, Any]:
    """Retrieve the publication status of a previously published blog or social post."""
    normalized_type = content_type.strip().lower()
    if "wordpress" in platform.strip().lower():
        normalized_type = "blog"

    try:
        validated = _GetPublishStatusInput(
            platform=platform,
            external_id=external_id,
            content_type=normalized_type,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return PublishStatusResult(
            platform=platform or "Unknown",
            content_type="social",
            external_id=external_id,
            status="failed",
            is_simulated=False,
            details=f"Invalid status request: {exc}",
        ).model_dump()

    try:
        mode = get_connector_mode()
        if validated.content_type == "blog":
            connector = get_blog_connector(mode=mode, status_db_path=_simulated_db_path())
        else:
            clean_platform = validated.platform.replace("(Simulated)", "").strip()
            connector = get_social_connector(
                clean_platform,
                mode=mode,
                status_db_path=_simulated_db_path(),
            )
        status_result = connector.get_publish_status(validated.external_id)
        return status_result.model_dump()
    except ConnectorError as exc:
        is_sim = os.getenv("CONNECTOR_MODE", "mock").strip().lower() == "mock"
        return PublishStatusResult(
            platform=validated.platform,
            content_type=validated.content_type,
            external_id=validated.external_id,
            status="failed",
            is_simulated=is_sim,
            details=str(exc),
        ).model_dump()


def get_server_settings(
    *,
    host: Optional[str] = None,
    port: Optional[int] = None,
    streamable_http_path: Optional[str] = None,
) -> tuple[str, int, str]:
    """Resolve host, port, and endpoint path from arguments or environment variables."""
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env")
    resolved_host = (host or os.getenv("MCP_SERVER_HOST", DEFAULT_MCP_HOST)).strip() or DEFAULT_MCP_HOST
    resolved_port = int(port if port is not None else os.getenv("MCP_SERVER_PORT", DEFAULT_MCP_PORT))
    resolved_path = (
        streamable_http_path
        or os.getenv("MCP_STREAMABLE_HTTP_PATH", DEFAULT_MCP_PATH)
    ).strip() or DEFAULT_MCP_PATH
    if not resolved_path.startswith("/"):
        resolved_path = f"/{resolved_path}"
    return resolved_host, resolved_port, resolved_path


def find_free_port(host: str = "127.0.0.1") -> int:
    """Bind an ephemeral socket briefly to allocate a free local TCP port for tests."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


class ManagedStreamableHTTPServer:
    """Context manager to start and cleanly stop the MCP Streamable HTTP server."""

    def __init__(
        self,
        *,
        host: str = DEFAULT_MCP_HOST,
        port: Optional[int] = None,
        streamable_http_path: str = DEFAULT_MCP_PATH,
        log_level: str = "warning",
        startup_timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port if port is not None else find_free_port(host)
        self.streamable_http_path = (
            streamable_http_path if streamable_http_path.startswith("/") else f"/{streamable_http_path}"
        )
        self.log_level = log_level
        self.startup_timeout = startup_timeout
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        """Full Streamable HTTP endpoint URL for MCPPublishingClient."""
        return f"http://{self.host}:{self.port}{self.streamable_http_path}"

    def start(self) -> "ManagedStreamableHTTPServer":
        """Start the uvicorn-backed Streamable HTTP MCP server in a background thread."""
        if self._thread is not None and self._thread.is_alive():
            return self

        starlette_app = mcp.streamable_http_app(
            host=self.host,
            streamable_http_path=self.streamable_http_path,
        )
        config = uvicorn.Config(
            starlette_app,
            host=self.host,
            port=self.port,
            log_level=self.log_level,
        )
        self._server = uvicorn.Server(config)
        # Avoid overriding process signal handlers when hosted in a background thread.
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

        deadline = time.monotonic() + self.startup_timeout
        while time.monotonic() < deadline:
            if not self._thread.is_alive():
                raise RuntimeError("MCP Streamable HTTP server thread exited during startup.")
            try:
                with socket.create_connection((self.host, self.port), timeout=0.2):
                    return self
            except OSError:
                time.sleep(0.05)

        self.stop()
        raise TimeoutError(
            f"MCP Streamable HTTP server did not start listening on {self.url} "
            f"within {self.startup_timeout}s."
        )

    def stop(self, timeout: float = 5.0) -> None:
        """Signal uvicorn to shut down cleanly and join its thread."""
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        self._server = None

    def __enter__(self) -> "ManagedStreamableHTTPServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()


def main() -> None:
    """Run the MCP publishing server over Streamable HTTP transport."""
    parser = argparse.ArgumentParser(description="Marketing AI MCP Publishing Server")
    parser.add_argument("--host", default=None, help="Bind host (default: MCP_SERVER_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default: MCP_SERVER_PORT or 8001)")
    parser.add_argument(
        "--path",
        default=None,
        help="Streamable HTTP endpoint path (default: MCP_STREAMABLE_HTTP_PATH or /mcp)",
    )
    args = parser.parse_args()

    host, port, path = get_server_settings(
        host=args.host,
        port=args.port,
        streamable_http_path=args.path,
    )
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        streamable_http_path=path,
    )


if __name__ == "__main__":
    main()
