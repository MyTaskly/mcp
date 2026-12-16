"""Tests for the OAuth 2.1 authorization server endpoints (src/oauth.py)."""

from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from starlette.applications import Starlette
from starlette.routing import Route

from src import oauth


@pytest.fixture
async def client(monkeypatch):
    async def fake_authenticate(username, password):
        return 5 if (username, password) == ("mario", "segreta") else None

    monkeypatch.setattr(oauth, "_authenticate_user", fake_authenticate)
    app = Starlette(routes=[
        Route("/oauth/register", oauth.dynamic_client_registration, methods=["POST"]),
        Route("/oauth/authorize", oauth.authorize_get, methods=["GET"]),
        Route("/oauth/authorize", oauth.authorize_post, methods=["POST"]),
    ])
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mcp.test") as http:
        yield http


async def _register(client, **body):
    payload = {"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"], **body}
    return await client.post("/oauth/register", json=payload)


async def test_login_page_escapes_client_controlled_values(client):
    registered = await _register(client, client_name='<script>alert("x")</script>')
    client_id = registered.json()["client_id"]
    response = await client.get("/oauth/authorize", params={
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
        "code_challenge": "abc",
        "state": '"><img src=x onerror=alert(1)>',
    })
    assert response.status_code == 200
    assert "<script>alert" not in response.text
    assert "<img src=x" not in response.text
    assert "&lt;script&gt;" in response.text


@pytest.mark.parametrize("uri", ["javascript:alert(1)", "data:text/html,hi", "https://", "relative/path"])
async def test_registration_rejects_dangerous_redirect_uris(client, uri):
    assert (await _register(client, redirect_uris=[uri])).status_code == 400


async def test_registration_accepts_native_app_schemes(client):
    for uri in ("cursor://anysphere.cursor-retrieval/oauth/callback", "http://localhost:33418/callback"):
        assert (await _register(client, redirect_uris=[uri])).status_code == 201


async def test_authorize_rejects_plain_pkce(client):
    client_id = (await _register(client)).json()["client_id"]
    response = await client.get("/oauth/authorize", params={
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
        "code_challenge": "abc",
        "code_challenge_method": "plain",
    })
    assert response.status_code == 400


async def test_authorize_redirect_url_encodes_state(client):
    client_id = (await _register(client)).json()["client_id"]
    state = "a b&c=d#e"
    response = await client.post("/oauth/authorize", data={
        "client_id": client_id,
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
        "code_challenge": "abc",
        "code_challenge_method": "S256",
        "state": state,
        "username": "mario",
        "password": "segreta",
    })
    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["state"] == [state]
    assert query["code"][0] in oauth._auth_codes
