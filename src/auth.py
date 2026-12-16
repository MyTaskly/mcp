"""JWT authentication for the MyTaskly MCP Server.

Two kinds of bearer tokens are accepted, and every code path (the HTTP auth
middleware and the per-tool check) validates them with the same rules
implemented in ``decode_mcp_token``:

- HS256 tokens minted by the MyTaskly backend (``create_mcp_jwt``): signed with
  JWT_SECRET_KEY (backend MCP_JWT_SECRET), ``iss`` = JWT_ISSUER and
  ``aud`` = MCP_AUDIENCE.
- RS256 tokens issued by this server's OAuth 2.1 flow (claude.ai, Claude Code,
  Cursor): signed with the in-process RSA key, ``iss`` = MCP_SERVER_URL and
  ``aud`` = the resource URL the client asked for (MCP_SERVER_URL or a path below it).

``sub`` must be the numeric MyTaskly user id; ``exp``, ``aud`` and ``iss`` are mandatory.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import jwt
from fastapi import Header, HTTPException
from fastmcp import Context
from fastmcp.server.dependencies import get_access_token, get_http_request

from src.config import settings

logger = logging.getLogger(__name__)


def _www_authenticate_header() -> str:
    """Build WWW-Authenticate header with OAuth discovery URL for RFC 9728."""
    base = settings.mcp_server_url.rstrip("/")
    return (
        f'Bearer realm="mcp", '
        f'resource_metadata="{base}/.well-known/oauth-protected-resource"'
    )


class AuthenticationError(Exception):
    """Raised when a bearer token is missing, malformed or not acceptable."""

    def __init__(self, message: str, error_description: str = "Invalid token"):
        super().__init__(message)
        self.error_description = error_description


def _audience_ok(audience: Any) -> bool:
    """Accept the backend audience or this server's resource URL (with or without a path)."""
    base_url = settings.mcp_server_url.rstrip("/")
    values = [audience] if isinstance(audience, str) else audience
    if not isinstance(values, list):
        return False
    for value in values:
        if not isinstance(value, str):
            continue
        if (
            value == settings.mcp_audience
            or value.rstrip("/") == base_url
            or value.startswith(base_url + "/")
        ):
            return True
    return False


def user_id_from_claims(claims: dict) -> int:
    """Return the MyTaskly user id carried in the ``sub`` claim."""
    sub = claims.get("sub")
    try:
        user_id = int(sub)
    except (TypeError, ValueError):
        raise AuthenticationError(f"Invalid 'sub' claim: {sub!r}", "Invalid subject")
    if user_id <= 0:
        raise AuthenticationError(f"Invalid 'sub' claim: {sub!r}", "Invalid subject")
    return user_id


def decode_mcp_token(token: str) -> dict:
    """Validate an MCP bearer token and return its claims.

    Raises:
        AuthenticationError: if the token is malformed, expired, signed with the wrong
            key/algorithm, or carries an unexpected audience, issuer or subject.
    """
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"Malformed token: {exc}", "Malformed token") from exc

    base_url = settings.mcp_server_url.rstrip("/")
    if alg == "RS256":
        # Token issued by our own OAuth 2.1 authorization server.
        from src.oauth import get_rsa_public_pem

        key: Any = get_rsa_public_pem()
        expected_issuer = base_url
    elif alg == settings.jwt_algorithm:
        # Token minted by the MyTaskly backend with the shared secret.
        if not settings.jwt_secret_configured:
            raise AuthenticationError(
                "JWT_SECRET_KEY is not configured: HS256 tokens cannot be verified",
                "Server misconfigured",
            )
        key = settings.jwt_secret_key
        expected_issuer = settings.jwt_issuer
    else:
        raise AuthenticationError(f"Unsupported token algorithm: {alg!r}", "Invalid algorithm")

    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[alg],
            options={
                "verify_signature": True,
                "verify_exp": True,
                # The audience is checked below: OAuth clients may send the resource
                # URL with or without trailing slash / path.
                "verify_aud": False,
                "require": ["sub", "exp", "aud", "iss"],
            },
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Token has expired", "Token expired") from exc
    except jwt.InvalidSignatureError as exc:
        raise AuthenticationError("Invalid token signature", "Invalid signature") from exc
    except jwt.MissingRequiredClaimError as exc:
        raise AuthenticationError(str(exc), "Missing claim") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError(f"Token decode error: {exc}", "Malformed token") from exc

    if not _audience_ok(claims.get("aud")):
        raise AuthenticationError(
            f"Invalid token audience {claims.get('aud')!r}. Expected: {settings.mcp_audience}",
            "Invalid audience",
        )
    if claims.get("iss") != expected_issuer:
        raise AuthenticationError(f"Invalid issuer: {claims.get('iss')!r}", "Invalid issuer")

    user_id_from_claims(claims)
    return claims


def extract_token_from_context(ctx: Optional[Context] = None) -> str:
    """
    Extract the Authorization header of the HTTP request carrying the current MCP message.

    Works for both transports: the Streamable HTTP POST /sse request, or the legacy
    SSE POST /messages/ request. The token stays in the HTTP header and is never
    exposed to the LLM.

    Raises:
        HTTPException: If the Authorization header is missing or there is no HTTP request
    """
    try:
        request = get_http_request()
    except (AttributeError, RuntimeError) as e:
        # Not running inside an HTTP request (e.g. stdio mode)
        raise HTTPException(
            status_code=401,
            detail=f"Cannot extract Authorization header from context: {str(e)}",
            headers={"WWW-Authenticate": _www_authenticate_header()},
        )

    authorization = request.headers.get("Authorization")
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Missing Authorization header in MCP request",
            headers={"WWW-Authenticate": _www_authenticate_header()},
        )
    return authorization


def verify_jwt_token(authorization: Optional[str] = Header(None)) -> int:
    """
    Verify a "Bearer <token>" Authorization header and return the user id.

    Raises:
        HTTPException: 401 if the header is missing or the token is not valid
    """
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Missing Authorization header",
            headers={"WWW-Authenticate": _www_authenticate_header()},
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Invalid Authorization header format. Expected: Bearer <token>",
            headers={"WWW-Authenticate": _www_authenticate_header()},
        )

    try:
        claims = decode_mcp_token(token.strip())
    except AuthenticationError as exc:
        raise HTTPException(
            status_code=401,
            detail=str(exc),
            headers={
                "WWW-Authenticate": _www_authenticate_header()
                + f', error="invalid_token", error_description="{exc.error_description}"'
            },
        )

    user_id = user_id_from_claims(claims)
    logger.debug("Authenticated user_id=%d", user_id)
    return user_id


def authenticate_from_context(ctx: Optional[Context] = None) -> int:
    """
    Return the authenticated MyTaskly user id for the current MCP request.

    The HTTP auth middleware has already validated the bearer token with
    ``decode_mcp_token`` and stored it on the request, so its claims are reused.
    If no validated token is available, the Authorization header is verified here.

    Raises:
        HTTPException: If authentication fails for any reason
    """
    access_token = get_access_token()
    claims = getattr(access_token, "claims", None) or {}
    if "sub" in claims:
        try:
            return user_id_from_claims(claims)
        except AuthenticationError:
            pass  # fall back to full verification below (raises a proper 401)

    authorization = extract_token_from_context(ctx)
    return verify_jwt_token(authorization)


def create_test_token(user_id: int, expires_minutes: int = 30) -> str:
    """
    Create an HS256 MCP token like the backend's create_mcp_jwt (development/testing only).

    In production, tokens should ONLY be created by the FastAPI Authorization Server.
    """
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "aud": settings.mcp_audience,
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=expires_minutes)).timestamp()),
        "scope": "tasks:read tasks:write categories:read categories:write notes:read notes:write",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
