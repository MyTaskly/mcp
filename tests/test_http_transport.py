"""Exercise the actual ASGI MCP protocol without calling a production service."""
import base64
import hashlib
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from src import oauth
from src.auth import create_test_token
from src.config import settings
from src.core.server import mcp
from src.tools.tasks import task_client


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, 'jwt_secret_key', token_urlsafe(48))
    monkeypatch.setattr(settings, 'jwt_algorithm', 'HS256')
    with TestClient(mcp.http_app(path='/sse', json_response=True, stateless_http=True)) as http:
        yield http


def rpc(client, method, token=None, params=None):
    headers = {'Accept': 'application/json, text/event-stream'}
    if token is not None:
        headers['Authorization'] = f'Bearer {token}'
    return client.post('/sse', headers=headers, json={
        'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {},
    })


def test_challenge_and_metadata_protect_streamable_http(client):
    response = rpc(client, 'tools/list')
    assert response.status_code == 401
    assert '/.well-known/oauth-protected-resource/sse' in response.headers['WWW-Authenticate']
    meta = client.get('/.well-known/oauth-protected-resource/sse').json()
    assert meta['resource'].endswith('/sse')
    assert meta['authorization_servers'] == [settings.mcp_server_url.rstrip('/')]
    assert client.get('/health').json()['status'] == 'ok'
    assert rpc(client, 'tools/list', 'not-a-token').status_code == 401


def test_auth_context_and_tool_schemas_use_the_signed_user_id(client, monkeypatch):
    auth = create_test_token(42)
    tools = rpc(client, 'tools/list', auth).json()['result']['tools']
    assert len(tools) == 18
    add_task = next(tool for tool in tools if tool['name'] == 'add_task')
    props = add_task['inputSchema']['properties']
    assert 'ctx' not in props and 'start_time' in props
    get_tasks = AsyncMock(return_value=[{'task_id': 1, 'title': 'Local meeting'}])
    monkeypatch.setattr(task_client, 'get_tasks', get_tasks)
    result = rpc(client, 'tools/call', auth, {'name': 'get_tasks', 'arguments': {'title': 'meeting'}})
    assert result.status_code == 200
    assert result.json()['result']['structuredContent']['tasks'][0]['title'] == 'Local meeting'
    get_tasks.assert_awaited_once_with(42, None, None, None, None)


def test_oauth_pkce_issues_an_access_token_accepted_by_mcp(client, monkeypatch):
    redirect_uri = 'http://127.0.0.1/callback'
    registered = client.post('/oauth/register', json={'redirect_uris': [redirect_uri]}).json()
    verifier = token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    validate = AsyncMock(return_value=17)
    monkeypatch.setattr(oauth, '_authenticate_user', validate)
    params = {
        'client_id': registered['client_id'], 'redirect_uri': redirect_uri, 'response_type': 'code',
        'resource': settings.mcp_server_url.rstrip('/') + '/sse',
        'code_challenge': challenge, 'code_challenge_method': 'S256', 'state': 'keep&this=unchanged',
    }
    authorize = client.get('/oauth/authorize', params=params)
    assert authorize.status_code == 200
    assert authorize.headers['Cache-Control'] == 'no-store'
    response = client.post('/oauth/authorize', data={**params, 'username': 'local', 'password': 'mocked'}, follow_redirects=False)
    assert response.status_code == 302
    callback = parse_qs(urlsplit(response.headers['Location']).query)
    assert callback['state'] == [params['state']]
    exchange = {
        'grant_type': 'authorization_code', 'code': callback['code'][0], 'redirect_uri': redirect_uri,
        'code_verifier': verifier, 'client_id': registered['client_id'],
    }
    token = client.post('/oauth/token', data=exchange)
    assert token.status_code == 200
    assert token.headers['Cache-Control'] == 'no-store'
    assert rpc(client, 'tools/list', token.json()['access_token']).status_code == 200
    assert client.post('/oauth/token', data=exchange).status_code == 400
