"""Shared pytest configuration.

Settings are read from the environment when ``src.config`` is first imported, so the
test configuration must be set before any ``src`` module is imported.
"""

import os

TEST_JWT_SECRET = "test-jwt-secret-for-unit-tests-only-0123456789"
TEST_API_KEY = "test-backend-api-key"
TEST_BACKEND_URL = "http://backend.test"
TEST_MCP_URL = "http://mcp.test"

os.environ.update(
    {
        "JWT_SECRET_KEY": TEST_JWT_SECRET,
        "FASTAPI_API_KEY": TEST_API_KEY,
        "FASTAPI_BASE_URL": TEST_BACKEND_URL,
        "MCP_SERVER_URL": TEST_MCP_URL,
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402

from tests.fake_backend import FakeBackend  # noqa: E402


@pytest.fixture
def fake_backend():
    """Route every backend call of the MCP clients to an in-memory fake backend."""
    from src.client import base
    from src.client.users import user_client

    backend = FakeBackend(secret=TEST_JWT_SECRET, api_key=TEST_API_KEY)
    previous_override = base.transport_override
    base.transport_override = httpx.MockTransport(backend.handle)
    base._http_client = None
    user_client._timezones.clear()
    try:
        yield backend
    finally:
        base.transport_override = previous_override
        base._http_client = None
        user_client._timezones.clear()
