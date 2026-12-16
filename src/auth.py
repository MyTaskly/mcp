"""Validate MCP access tokens once and use FastMCP's authenticated context."""

from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException
from fastmcp import Context
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.server.dependencies import get_access_token

from src.config import settings


def decode_token(token: str) -> dict:
    """Accept only tokens issued for this MCP service."""
    base = settings.mcp_server_url.rstrip('/')
    alg = jwt.get_unverified_header(token).get('alg')
    if alg == 'RS256':
        from src.oauth import get_rsa_public_pem

        key = get_rsa_public_pem()
        issuer = base
    elif alg == 'HS256' and settings.jwt_algorithm == 'HS256' and settings.jwt_secret_key:
        key = settings.jwt_secret_key
        issuer = settings.jwt_issuer
    else:
        raise jwt.InvalidAlgorithmError('Unsupported token algorithm')
    claims = jwt.decode(
        token, key, algorithms=[alg], issuer=issuer,
        audience=[settings.mcp_audience, base, base + '/', base + '/sse', base + '/sse/'],
        options={'require': ['iss', 'aud', 'sub', 'iat', 'exp']},
    )
    if int(claims['sub']) <= 0 or not isinstance(claims.get('scope'), str):
        raise jwt.InvalidTokenError('Invalid token claims')
    return claims


class MCPTokenVerifier(TokenVerifier):
    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = decode_token(token)
            return AccessToken(
                token=token, client_id=claims['sub'], scopes=claims['scope'].split(),
                expires_at=int(claims['exp']),
            )
        except (jwt.PyJWTError, ValueError, TypeError, OverflowError):
            return None


def verify_jwt_token(authorization: str | None = None) -> int:
    """Compatibility helper for local verification outside an MCP request."""
    if not authorization:
        raise HTTPException(status_code=401, detail='Missing Authorization header')
    scheme, _, token = authorization.partition(' ')
    if scheme.lower() != 'bearer' or not token.strip():
        raise HTTPException(status_code=401, detail='Invalid Authorization header')
    try:
        return int(decode_token(token.strip())['sub'])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail='Token has expired') from exc
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=401, detail='Invalid token') from exc


def authenticate_from_context(ctx: Context) -> int:
    access = get_access_token()
    if not access:
        raise HTTPException(status_code=401, detail='Authentication required')
    return int(access.client_id)


def create_test_token(user_id: int, expires_minutes: int = 30) -> str:
    """Mint a local development token using the configured development key."""
    if not settings.jwt_secret_key:
        raise ValueError('Configure a development JWT_SECRET_KEY first')
    now = datetime.now(timezone.utc)
    return jwt.encode({
        'sub': str(user_id), 'aud': settings.mcp_audience, 'iss': settings.jwt_issuer,
        'iat': now, 'exp': now + timedelta(minutes=expires_minutes),
        'scope': 'tasks:read tasks:write categories:read categories:write notes:read notes:write',
    }, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
