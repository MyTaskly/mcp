"""ASGI application exposing the MCP server over both HTTP transports on /sse.

Clients in the wild use two different MCP HTTP transports against the same URL
(``https://<host>/sse``):

- Streamable HTTP (MCP 2025-03-26+): ``POST /sse`` for every message, then
  ``GET``/``DELETE /sse`` carrying an ``Mcp-Session-Id`` header. Used by claude.ai,
  Claude Code, Cursor and ``agents.mcp.MCPServerStreamableHttp``.
- Legacy HTTP+SSE (MCP 2024-11-05): ``GET /sse`` opens an event stream that announces
  ``/messages/?session_id=...``, where the client then POSTs its messages. Used by
  ``agents.mcp.MCPServerSse`` (the MyTaskly backend chat, voice and Telegram bot).

Serving only Streamable HTTP makes every legacy ``GET /sse`` fail with 400, so this
module routes each request to the right FastMCP app. Streamable HTTP requests are
handled exactly as by ``mcp.run(transport="http", path="/sse")``. Both apps share
the same auth provider, so the same bearer tokens work on either transport.
"""

from __future__ import annotations

import fastmcp
from starlette.types import ASGIApp, Receive, Scope, Send

from src.core.server import mcp

MCP_PATH = "/sse"


def _is_legacy_sse_request(scope: Scope, message_path: str) -> bool:
    """True for requests that belong to the legacy HTTP+SSE transport."""
    path = scope.get("path", "")
    message_prefix = message_path.rstrip("/")
    if path == message_prefix or path.startswith(message_prefix + "/"):
        return True
    if path.rstrip("/") != MCP_PATH or scope.get("method") != "GET":
        return False
    # A Streamable HTTP client only issues GET /sse after initialization, always
    # with its session id. A GET without it is a legacy client opening its stream.
    return not any(name == b"mcp-session-id" for name, _ in scope.get("headers", []))


class MCPTransportRouter:
    """Dispatch requests between the Streamable HTTP app and the legacy SSE app.

    Everything that is not legacy SSE traffic (including OAuth/health routes and the
    ASGI lifespan) goes to the Streamable HTTP app. Its lifespan also enters the
    FastMCP server lifespan that the SSE sessions rely on.
    """

    def __init__(self, http_app: ASGIApp, sse_app: ASGIApp, message_path: str):
        self.http_app = http_app
        self.sse_app = sse_app
        self.message_path = message_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _is_legacy_sse_request(scope, self.message_path):
            await self.sse_app(scope, receive, send)
        else:
            await self.http_app(scope, receive, send)


def create_app() -> MCPTransportRouter:
    """Build the ASGI app serving Streamable HTTP and legacy SSE on ``/sse``."""
    message_path = fastmcp.settings.message_path  # "/messages/"
    http_app = mcp.http_app(path=MCP_PATH, transport="http")
    sse_app = mcp.http_app(path=MCP_PATH, transport="sse")
    return MCPTransportRouter(http_app=http_app, sse_app=sse_app, message_path=message_path)
