"""End-to-end tests of the HTTP transports on /sse (real uvicorn server, fake backend).

The MyTaskly backend connects with agents.mcp.MCPServerSse (legacy SSE: GET /sse +
POST /messages/) or MCPServerStreamableHttp (POST /sse); claude.ai and Claude Code use
Streamable HTTP. Both must work on the same URL with the backend's HS256 MCP token.
"""

import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport

from src.auth import create_test_token
from src.client import base
from src.core.app import _is_legacy_sse_request, create_app
from tests.conftest import TEST_API_KEY, TEST_JWT_SECRET
from tests.fake_backend import FakeBackend

USER_ID = 11
OTHER_USER_ID = 12


@pytest.fixture(scope="module")
def live_server():
    backend = FakeBackend(secret=TEST_JWT_SECRET, api_key=TEST_API_KEY)
    general = backend.add_category(USER_ID, "Generale")
    backend.add_task(USER_ID, general, "Task utente")
    backend.add_task(OTHER_USER_ID, backend.add_category(OTHER_USER_ID, "Generale"), "Task altrui")

    previous_override = base.transport_override
    base.transport_override = httpx.MockTransport(backend.handle)
    base._http_client = None

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "MCP server did not start"

    yield f"http://127.0.0.1:{port}", backend

    server.should_exit = True
    thread.join(timeout=10)
    base.transport_override = previous_override
    base._http_client = None


def _headers(user_id=USER_ID):
    return {"Authorization": f"Bearer {create_test_token(user_id)}"}


async def test_streamable_http_create_and_delete_task(live_server):
    url, backend = live_server
    async with Client(StreamableHttpTransport(f"{url}/sse", headers=_headers())) as client:
        names = {tool.name for tool in await client.list_tools()}
        assert {"add_task", "delete_task", "get_tasks", "add_multiple_tasks", "delete_category"} <= names

        created = await client.call_tool("add_task", {"title": "Via streamable", "end_time": "2026-05-04 10:00:00"})
        task_id = created.structured_content["task_id"]
        assert backend.tasks[task_id]["user_id"] == USER_ID

        deleted = await client.call_tool("delete_task", {"task_id": task_id})
        assert deleted.structured_content == {"success": True, "task_id": task_id}
        assert task_id not in backend.tasks


async def test_legacy_sse_transport_and_user_isolation(live_server):
    url, _ = live_server
    async with Client(SSETransport(f"{url}/sse", headers=_headers())) as client:
        assert "get_tasks" in {tool.name for tool in await client.list_tools()}
        result = await client.call_tool("get_tasks", {})
        assert [t["title"] for t in result.structured_content["tasks"]] == ["Task utente"]

    async with Client(SSETransport(f"{url}/sse", headers=_headers(OTHER_USER_ID))) as client:
        result = await client.call_tool("get_tasks", {})
        assert [t["title"] for t in result.structured_content["tasks"]] == ["Task altrui"]


async def test_tool_errors_reach_the_model(live_server):
    url, _ = live_server
    async with Client(StreamableHttpTransport(f"{url}/sse", headers=_headers())) as client:
        result = await client.call_tool("delete_task", {"task_id": 424242}, raise_on_error=False)
        assert result.is_error
        assert "Task not found" in result.content[0].text


async def test_requests_without_valid_token_are_rejected(live_server):
    url, _ = live_server
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(f"{url}/sse")
        assert response.status_code == 401
        assert "resource_metadata=" in response.headers["www-authenticate"]

        response = await http.post(f"{url}/sse", json={})
        assert response.status_code == 401

        response = await http.post(f"{url}/messages/?session_id=abc", json={})
        assert response.status_code == 401

        token = create_test_token(USER_ID, expires_minutes=-1)
        response = await http.post(f"{url}/sse", json={}, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401

        assert (await http.get(f"{url}/health")).status_code == 200
        assert (await http.get(f"{url}/.well-known/oauth-protected-resource/sse")).status_code == 200


def test_legacy_sse_routing_rules():
    def scope(method, path, headers=()):
        return {"type": "http", "method": method, "path": path, "headers": list(headers)}

    assert _is_legacy_sse_request(scope("GET", "/sse"), "/messages/")
    assert _is_legacy_sse_request(scope("GET", "/sse/"), "/messages/")
    assert _is_legacy_sse_request(scope("POST", "/messages/"), "/messages/")
    # Streamable HTTP traffic keeps going to the Streamable HTTP app
    assert not _is_legacy_sse_request(scope("POST", "/sse"), "/messages/")
    assert not _is_legacy_sse_request(scope("DELETE", "/sse"), "/messages/")
    assert not _is_legacy_sse_request(scope("GET", "/sse", [(b"mcp-session-id", b"abc")]), "/messages/")
    assert not _is_legacy_sse_request(scope("GET", "/messagesX"), "/messages/")
    assert not _is_legacy_sse_request(scope("GET", "/health"), "/messages/")
