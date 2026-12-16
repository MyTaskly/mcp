"""Tests for authentication module."""

import time

import jwt
import pytest
from fastapi import HTTPException

from src import auth
from src.auth import (
    AuthenticationError,
    authenticate_from_context,
    create_test_token,
    decode_mcp_token,
    verify_jwt_token,
)
from src.config import Settings, settings
from src.core.server import MCPTokenVerifier
from src.oauth import _issue_mcp_jwt
from tests.conftest import TEST_JWT_SECRET, TEST_MCP_URL


def _backend_token(**overrides):
    """HS256 token shaped like the backend's create_mcp_jwt()."""
    now = int(time.time())
    payload = {
        "sub": "123",
        "aud": "mcp://mytaskly-mcp-server",
        "iss": "https://api.mytasklyapp.com",
        "iat": now,
        "exp": now + 600,
        "scope": "tasks:read tasks:write",
    }
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    return jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")


def test_create_test_token():
    """Test JWT token creation."""
    token = create_test_token(user_id=123, expires_minutes=30)
    assert isinstance(token, str)
    assert len(token) > 50  # JWT tokens are long


def test_verify_valid_token():
    """Test verification of valid JWT token."""
    user_id = 123
    token = create_test_token(user_id=user_id)
    auth_header = f"Bearer {token}"

    verified_user_id = verify_jwt_token(auth_header)
    assert verified_user_id == user_id


def test_verify_backend_token():
    """Tokens minted like the backend's create_mcp_jwt are accepted."""
    assert verify_jwt_token(f"Bearer {_backend_token()}") == 123


def test_verify_missing_token():
    """Test verification fails with missing token."""
    with pytest.raises(HTTPException) as exc_info:
        verify_jwt_token(None)

    assert exc_info.value.status_code == 401
    assert "Missing Authorization header" in str(exc_info.value.detail)


def test_verify_invalid_format():
    """Test verification fails with invalid format."""
    with pytest.raises(HTTPException) as exc_info:
        verify_jwt_token("InvalidFormat")

    assert exc_info.value.status_code == 401


def test_verify_expired_token():
    """Test verification fails with expired token."""
    # Create token that expires immediately
    token = create_test_token(user_id=123, expires_minutes=-1)
    auth_header = f"Bearer {token}"

    with pytest.raises(HTTPException) as exc_info:
        verify_jwt_token(auth_header)

    assert exc_info.value.status_code == 401
    assert "expired" in str(exc_info.value.detail).lower()


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": None},  # backend user access tokens have no audience
        {"iss": None},
        {"iss": "https://evil.example"},
        {"aud": "https://another-service.example"},
        {"sub": "not-a-number"},
        {"sub": "0"},
    ],
)
def test_decode_rejects_bad_claims(overrides):
    with pytest.raises(AuthenticationError):
        decode_mcp_token(_backend_token(**overrides))


def test_decode_rejects_wrong_secret_and_alg_none():
    now = int(time.time())
    payload = {"sub": "1", "aud": "mcp://mytaskly-mcp-server", "iss": "https://api.mytasklyapp.com", "exp": now + 60}
    with pytest.raises(AuthenticationError):
        decode_mcp_token(jwt.encode(payload, "another-secret-with-enough-length-1234", algorithm="HS256"))
    with pytest.raises(AuthenticationError):
        decode_mcp_token(jwt.encode(payload, None, algorithm="none"))


def test_backend_user_access_token_is_not_an_mcp_token():
    """The per-user tokens sent to the backend must not authenticate MCP requests."""
    token = jwt.encode(
        {"sub": "123", "type": "access", "exp": int(time.time()) + 600},
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(HTTPException):
        verify_jwt_token(f"Bearer {token}")


def test_hs256_rejected_when_secret_not_configured(monkeypatch):
    token = _backend_token()
    monkeypatch.setattr(settings, "jwt_secret_key", "change-this-secret-key-in-production")
    with pytest.raises(AuthenticationError):
        decode_mcp_token(token)


@pytest.mark.parametrize("audience", [f"{TEST_MCP_URL}/sse", f"{TEST_MCP_URL}/", TEST_MCP_URL])
def test_oauth_rs256_token_accepted_by_tool_auth(audience):
    """OAuth tokens carry the resource URL (e.g. .../sse) as audience.

    Regression: the per-tool check used to accept only the base URL, so every tool
    call from claude.ai / Claude Code failed with 'Invalid token audience'.
    """
    token = _issue_mcp_jwt(42, audience=audience)
    assert verify_jwt_token(f"Bearer {token}") == 42


def test_oauth_rs256_token_needs_our_issuer():
    from src.oauth import _rsa_key_id, _rsa_private_pem

    now = int(time.time())
    forged = jwt.encode(
        {"sub": "42", "aud": f"{TEST_MCP_URL}/sse", "iss": "https://api.mytasklyapp.com", "exp": now + 60},
        _rsa_private_pem,
        algorithm="RS256",
        headers={"kid": _rsa_key_id},
    )
    with pytest.raises(AuthenticationError):
        decode_mcp_token(forged)


async def test_verifier_returns_access_token_with_claims():
    verifier = MCPTokenVerifier(base_url=TEST_MCP_URL)
    access_token = await verifier.verify_token(_backend_token())
    assert access_token is not None
    assert access_token.client_id == "123"
    assert access_token.claims["sub"] == "123"
    assert "tasks:read" in access_token.scopes

    assert await verifier.verify_token(_backend_token(aud=None)) is None
    assert await verifier.verify_token("not-a-jwt") is None


def test_authenticate_from_context_uses_validated_token(monkeypatch):
    class _Token:
        claims = {"sub": "77"}

    monkeypatch.setattr(auth, "get_access_token", lambda: _Token())
    assert authenticate_from_context(None) == 77


def test_settings_flag_placeholder_secret():
    insecure = Settings(jwt_secret_key="change-this-secret-key-in-production", fastapi_api_key="")
    assert not insecure.jwt_secret_configured
    assert len(insecure.security_problems()) == 2
    assert Settings(jwt_secret_key="x" * 40, fastapi_api_key="k").security_problems() == []
