"""Base HTTP client with authentication and common request methods."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import httpx
import jwt
from fastmcp.exceptions import ToolError

from src.config import settings

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0

# One pooled AsyncClient per event loop: reusing connections avoids a new TCP/TLS
# handshake for every backend call (several per tool call). The loop check keeps it
# safe when code runs on different event loops (e.g. tests).
_http_client: Optional[httpx.AsyncClient] = None
_http_client_loop: Optional[asyncio.AbstractEventLoop] = None
# Tests can inject an httpx.MockTransport here.
transport_override: Optional[httpx.AsyncBaseTransport] = None


def _get_http_client() -> httpx.AsyncClient:
    global _http_client, _http_client_loop
    loop = asyncio.get_running_loop()
    if _http_client is None or _http_client.is_closed or _http_client_loop is not loop:
        transport = transport_override or httpx.AsyncHTTPTransport(retries=1)
        _http_client = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, transport=transport)
        _http_client_loop = loop
    return _http_client


async def aclose_http_client() -> None:
    """Close the shared HTTP client (called on server shutdown)."""
    global _http_client, _http_client_loop
    client = _http_client
    _http_client = None
    _http_client_loop = None
    if client is not None and not client.is_closed:
        try:
            await client.aclose()
        except RuntimeError:
            # Created on an event loop that no longer exists: nothing to release.
            pass


class BackendError(ToolError):
    """A MyTaskly FastAPI backend call failed.

    Subclasses ToolError so FastMCP always forwards the message to the model, which
    can explain the actual problem (e.g. "Task not found") instead of a generic error.
    """

    def __init__(self, status_code: Optional[int], detail: str):
        self.status_code = status_code
        self.detail = detail
        if status_code is None:
            message = f"MyTaskly API unreachable: {detail}"
        else:
            message = f"MyTaskly API error {status_code}: {detail}"
        super().__init__(message)


def _error_detail(response: httpx.Response) -> str:
    """Extract a readable error message from a backend error response."""
    try:
        body = response.json()
    except ValueError:
        return (response.text or "").strip()[:300] or response.reason_phrase

    detail = body.get("detail", body) if isinstance(body, dict) else body
    if isinstance(detail, list):
        # FastAPI validation errors: [{"loc": [...], "msg": "..."}]
        parts = []
        for err in detail[:5]:
            if isinstance(err, dict):
                loc = ".".join(str(p) for p in err.get("loc", [])[1:]) or "body"
                parts.append(f"{loc}: {err.get('msg', err)}")
            else:
                parts.append(str(err))
        return "; ".join(parts)
    if isinstance(detail, dict):
        return str(detail.get("error") or detail.get("message") or detail)
    return str(detail)[:300]


class BaseClient:
    """Base HTTP client for communicating with MyTaskly FastAPI server."""

    timeout = DEFAULT_TIMEOUT

    @property
    def base_url(self) -> str:
        return settings.fastapi_base_url.rstrip("/")

    @property
    def api_key(self) -> str:
        return settings.fastapi_api_key

    async def _get_user_token(self, user_id: int) -> str:
        """
        Generate a JWT token for the user to authenticate with FastAPI.

        This token is separate from the MCP authentication token.
        It's used by the MCP server to act on behalf of the user when
        calling FastAPI backend endpoints. It is signed with the same
        JWT_SECRET_KEY the backend uses to verify its access tokens.

        Args:
            user_id: User ID to generate token for

        Returns:
            JWT token string
        """
        now = datetime.now(timezone.utc)
        payload = {
            "sub": str(user_id),
            # user_id esplicito: il backend non lo confonde con uno username
            "uid": int(user_id),
            "type": "access",
            "exp": int((now + timedelta(minutes=30)).timestamp()),
        }
        return jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256")

    def _get_headers(self, token: Optional[str] = None) -> Dict[str, str]:
        """
        Build request headers with API key and optional Bearer token.

        Args:
            token: Optional JWT token for user authentication

        Returns:
            Headers dictionary
        """
        headers = {
            "X-API-Key": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        token: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """
        Send a request to the backend and return the decoded JSON body.

        Raises:
            BackendError: on network errors and on any non-2xx response
        """
        client = _get_http_client()
        try:
            response = await client.request(
                method,
                f"{self.base_url}{path}",
                headers=self._get_headers(token),
                params=params,
                json=json,
                timeout=self.timeout,
            )
        except httpx.TimeoutException as exc:
            logger.warning("Backend timeout: %s %s", method, path)
            raise BackendError(None, f"timeout calling {method} {path}") from exc
        except httpx.HTTPError as exc:
            logger.warning("Backend request failed: %s %s (%s)", method, path, exc)
            raise BackendError(None, f"{type(exc).__name__} calling {method} {path}") from exc

        if not response.is_success:
            detail = _error_detail(response)
            logger.info("Backend %s %s -> %d: %s", method, path, response.status_code, detail)
            raise BackendError(response.status_code, detail)

        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise BackendError(response.status_code, f"invalid JSON from {method} {path}") from exc

    async def _get(self, path: str, token: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Generic GET request (raises BackendError on failure)."""
        return await self._request("GET", path, token, params=params)

    async def _post(self, path: str, token: str, json: Dict[str, Any]) -> Any:
        """Generic POST request (raises BackendError on failure)."""
        return await self._request("POST", path, token, json=json)

    async def _put(self, path: str, token: str, json: Dict[str, Any]) -> Any:
        """Generic PUT request (raises BackendError on failure)."""
        return await self._request("PUT", path, token, json=json)

    async def _delete(self, path: str, token: str) -> Any:
        """Generic DELETE request (raises BackendError on failure)."""
        return await self._request("DELETE", path, token)

    async def _get_no_auth(self, path: str) -> Dict[str, Any]:
        """
        Generic GET request without user authentication (for health checks).

        Returns:
            {"status": "healthy"|"unhealthy", "code": <HTTP status>}
        """
        client = _get_http_client()
        response = await client.get(f"{self.base_url}{path}", timeout=10.0)
        return {
            "status": "healthy" if response.is_success else "unhealthy",
            "code": response.status_code,
        }
