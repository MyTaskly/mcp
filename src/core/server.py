"""MCP server instance with all tools registered."""

import json
import logging
import functools
from contextlib import asynccontextmanager
from fastmcp import FastMCP
from fastmcp.server.auth import TokenVerifier, AccessToken
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from src.auth import AuthenticationError, decode_mcp_token
from src.client.base import aclose_http_client
from src.config import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# JWT verifier: wraps our RS256 OAuth flow + legacy HS256 support
# ---------------------------------------------------------------------------


class MCPTokenVerifier(TokenVerifier):
    """
    FastMCP TokenVerifier that validates the bearer tokens accepted by this server.

    Supports RS256 tokens (issued via our OAuth 2.1 flow for Claude/Cursor) and
    HS256 tokens minted by the MyTaskly backend (create_mcp_jwt). Validation rules
    live in src.auth.decode_mcp_token and are shared with the per-tool check.
    """

    async def verify_token(self, token: str) -> AccessToken | None:
        """Validate a Bearer token and return AccessToken if valid."""
        try:
            claims = decode_mcp_token(token)
        except AuthenticationError as exc:
            logger.info("verify_token: token rejected (%s)", exc)
            return None

        user_id = int(claims["sub"])
        scope = claims.get("scope", "")
        scopes = scope.split() if isinstance(scope, str) else [str(s) for s in scope or []]
        logger.debug("verify_token: authenticated user_id=%d", user_id)
        return AccessToken(
            token=token,
            client_id=str(user_id),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            claims=claims,
        )


# Create the JWT verifier — protects the SSE endpoint so Claude/Cursor see
# a proper 401 + WWW-Authenticate header and trigger the OAuth 2.1 flow.
_jwt_verifier = MCPTokenVerifier(
    base_url=settings.mcp_server_url.rstrip("/"),
    required_scopes=[],  # scope enforced per-tool via authenticate_from_context
)


# ---------------------------------------------------------------------------
# Logging middleware
# ---------------------------------------------------------------------------


class AuthDebugMiddleware(BaseHTTPMiddleware):
    """Log every request with its auth status to diagnose token issues."""

    async def dispatch(self, request: Request, call_next):
        auth = request.headers.get("Authorization", "")
        session_id = request.headers.get("Mcp-Session-Id", "")
        proto = request.headers.get(
            "MCP-Protocol-Version", request.headers.get("mcp-protocol-version", "")
        )
        accept = request.headers.get("Accept", "")

        # Log every request to /sse or OAuth endpoints for tracing
        is_sse = request.url.path in ("/sse", "/messages")
        is_oauth = request.url.path.startswith("/oauth") or request.url.path.startswith(
            "/.well-known"
        )
        if auth or is_sse or is_oauth:
            preview = (auth[:40] + "...") if len(auth) > 40 else auth
            logger.info(
                "[REQ] %s %s | Auth: %s | Session: %s | Proto: %s | Accept: %s",
                request.method,
                request.url.path,
                preview or "(none)",
                session_id or "(none)",
                proto or "(none)",
                accept[:60] or "(none)",
            )
            if auth.lower().startswith("bearer "):
                token = auth.split(" ", 1)[1].strip()
                try:
                    import jwt as pyjwt

                    hdr = pyjwt.get_unverified_header(token)
                    payload = pyjwt.decode(
                        token,
                        options={
                            "verify_signature": False,
                            "verify_exp": False,
                            "verify_aud": False,
                        },
                    )
                    logger.info(
                        "[REQ-AUTH] kid=%r alg=%r iss=%r aud=%r sub=%r exp=%r",
                        hdr.get("kid"),
                        hdr.get("alg"),
                        payload.get("iss"),
                        payload.get("aud"),
                        payload.get("sub"),
                        payload.get("exp"),
                    )
                except Exception as exc:
                    logger.warning("[REQ-AUTH] cannot inspect bearer token: %s", exc)

        response = await call_next(request)

        if auth or is_sse or is_oauth or response.status_code in (400, 401, 403, 405):
            logger.info("[RES] %s %s → %d", request.method, request.url.path, response.status_code)

        return response


def _serialize(obj):
    """Serialize object to JSON-safe string, truncating if too long."""
    try:
        s = json.dumps(obj, ensure_ascii=False, default=str)
        if len(s) > 2000:
            s = s[:2000] + "... [truncated]"
        return s
    except Exception:
        return repr(obj)


def log_tool(fn):
    """Decorator that logs tool input parameters and output result."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        tool_name = fn.__name__
        import inspect

        sig = inspect.signature(fn)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        params = {k: v for k, v in bound.arguments.items() if k != "ctx"}
        # Titoli, note e descrizioni sono dati personali: a INFO solo il nome
        # del tool e i parametri valorizzati, il contenuto completo a DEBUG.
        logger.info(
            "[TOOL] %s called with %s",
            tool_name,
            sorted(k for k, v in params.items() if v is not None),
        )
        logger.debug("[TOOL] %s INPUT: %s", tool_name, _serialize(params))
        try:
            result = await fn(*args, **kwargs)
            logger.debug("[TOOL] %s OUTPUT: %s", tool_name, _serialize(result))
            return result
        except Exception as e:
            logger.error(f"[TOOL] {tool_name} ERROR: {e}")
            raise

    return wrapper


# ---------------------------------------------------------------------------
# MCP server instance — auth= ensures SSE endpoint returns 401 + WWW-Authenticate
# so Claude Code / Cursor trigger the OAuth 2.1 browser flow automatically.
# ---------------------------------------------------------------------------

@asynccontextmanager
async def _server_lifespan(server: FastMCP):
    """Close the shared HTTP client used to call the FastAPI backend on shutdown."""
    try:
        yield {}
    finally:
        await aclose_http_client()


mcp = FastMCP(
    name=settings.mcp_server_name,
    version=settings.mcp_server_version,
    instructions=(
        "MyTaskly è un'app mobile di gestione produttività. "
        "Questo server MCP permette di creare, consultare e modificare task, categorie e note dell'utente. "
        "I task hanno titolo, priorità (Alta/Media/Bassa), stato (In sospeso/Completato/Annullato), scadenza e categoria. "
        "Le categorie organizzano i task in gruppi (es. Lavoro, Casa, Sport). "
        "Le note sono post-it digitali con testo libero e colore. "
        "Usa i tool 'show_*' per visualizzare dati nell'app mobile, e i tool 'get_*' per elaborazione interna."
    ),
    auth=_jwt_verifier,
    lifespan=_server_lifespan,
)

# NOTE:
# FastMCP 3.x middleware hooks are not compatible with Starlette BaseHTTPMiddleware
# classes passed through mcp.add_middleware(...). Keeping this enabled causes
# request validation warnings and can break initialize handshakes (-32602) in
# clients like Cursor/Claude.
#
# If request tracing is needed again, re-add logging via FastMCP-native
# middleware hooks (not BaseHTTPMiddleware).
# mcp.add_middleware(AuthDebugMiddleware)

# Import and register all tools
from src.tools.categories import (
    get_my_categories,
    create_category,
    update_category,
    delete_category,
    show_categories_to_user,
    show_category_details,
)

from src.tools.tasks import (
    get_tasks,
    update_task,
    complete_task,
    delete_task,
    get_task_stats,
    get_overdue_tasks,
    get_upcoming_tasks,
    add_task,
    show_tasks_to_user,
)

from src.tools.notes import get_notes, create_note, update_note, delete_note, show_notes_to_user

from src.tools.meta import add_multiple_tasks

from src.tools.health import health_check

# Register category tools
mcp.tool()(log_tool(get_my_categories))
mcp.tool()(log_tool(create_category))
mcp.tool()(log_tool(update_category))
mcp.tool()(log_tool(delete_category))
mcp.tool()(log_tool(show_categories_to_user))
mcp.tool()(log_tool(show_category_details))

# Register task tools
mcp.tool()(log_tool(get_tasks))
mcp.tool()(log_tool(update_task))
mcp.tool()(log_tool(complete_task))
mcp.tool()(log_tool(delete_task))
mcp.tool()(log_tool(get_task_stats))
mcp.tool()(log_tool(get_overdue_tasks))
mcp.tool()(log_tool(get_upcoming_tasks))
mcp.tool()(log_tool(add_task))
mcp.tool()(log_tool(show_tasks_to_user))

# Register note tools
mcp.tool()(log_tool(get_notes))
mcp.tool()(log_tool(create_note))
mcp.tool()(log_tool(update_note))
mcp.tool()(log_tool(delete_note))
mcp.tool()(log_tool(show_notes_to_user))

# Register meta tools (the backend chat/voice prompts use it for 2+ tasks)
mcp.tool()(log_tool(add_multiple_tasks))

# Register health check (no auth required)
# mcp.tool()(log_tool(health_check))

# ---------------------------------------------------------------------------
# OAuth 2.1 routes (Claude.ai / Claude Code support)
# ---------------------------------------------------------------------------
from src.oauth import (
    jwks_endpoint,
    protected_resource_metadata,
    authorization_server_metadata,
    dynamic_client_registration,
    authorize_get,
    authorize_post,
    token_endpoint,
)

# ---------------------------------------------------------------------------
# Health check — no auth required, used by Railway / load balancers
# ---------------------------------------------------------------------------
from starlette.responses import JSONResponse as _JSONResponse


async def _health_handler(request: Request) -> Response:
    return _JSONResponse({"status": "ok", "server": settings.mcp_server_name})  # type: ignore[return-value]


mcp.custom_route("/health", methods=["GET"])(_health_handler)

mcp.custom_route("/.well-known/jwks.json", methods=["GET"])(jwks_endpoint)
mcp.custom_route("/.well-known/oauth-protected-resource", methods=["GET"])(
    protected_resource_metadata
)
# Path-scoped variant: claude.ai first tries /.well-known/oauth-protected-resource/sse
# before falling back to the non-scoped form (RFC 9728 §4.2).
mcp.custom_route("/.well-known/oauth-protected-resource/sse", methods=["GET"])(
    protected_resource_metadata
)
mcp.custom_route("/.well-known/oauth-authorization-server", methods=["GET"])(
    authorization_server_metadata
)
mcp.custom_route("/oauth/register", methods=["POST"])(dynamic_client_registration)
mcp.custom_route("/oauth/authorize", methods=["GET"])(authorize_get)
mcp.custom_route("/oauth/authorize", methods=["POST"])(authorize_post)
mcp.custom_route("/oauth/token", methods=["POST"])(token_endpoint)
