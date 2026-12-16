"""Tools and OAuth endpoints exposed over Streamable HTTP at /sse."""

import functools
import logging
from collections.abc import Callable

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import RemoteAuthProvider
from fastmcp.server.dependencies import get_access_token
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from src.auth import MCPTokenVerifier
from src.config import settings
from src.oauth import (
    authorization_server_metadata, authorize_get, authorize_post,
    dynamic_client_registration, jwks_endpoint, protected_resource_metadata, token_endpoint,
)
from src.tools.categories import (
    create_category, get_my_categories, show_categories_to_user, show_category_details,
    update_category,
)
from src.tools.notes import create_note, delete_note, get_notes, show_notes_to_user, update_note
from src.tools.tasks import (
    add_task, complete_task, get_overdue_tasks, get_task_stats, get_tasks,
    get_upcoming_tasks, show_tasks_to_user, update_task,
)

logger = logging.getLogger(__name__)
base_url = settings.mcp_server_url.rstrip('/')


class MyTasklyAuth(RemoteAuthProvider):
    def get_routes(self, mcp_path: str | None = None) -> list[Route]:
        routes = super().get_routes(mcp_path)
        # Preserve the exact issuer used by /oauth/token and discovery. The
        # default AnyHttpUrl serializer adds a slash to a host-only issuer.
        return [Route(route.path, protected_resource_metadata, methods=['GET', 'OPTIONS'])
                if route.path.startswith('/.well-known/oauth-protected-resource') else route
                for route in routes]


mcp = FastMCP(
    name=settings.mcp_server_name,
    version=settings.mcp_server_version,
    instructions=(
        'MyTaskly gestisce task, categorie e note. '
        'Usa i tool show_* per mostrare dati nell’app e i tool get_* per elaborazione interna.'
    ),
    auth=MyTasklyAuth(
        token_verifier=MCPTokenVerifier(), authorization_servers=[AnyHttpUrl(base_url)],
        base_url=base_url, scopes_supported=['mcp:tools'], resource_name=settings.mcp_server_name,
    ),
)


def register(scope: str, *tools: Callable) -> None:
    def enforce(tool: Callable) -> Callable:
        @functools.wraps(tool)
        async def wrapper(*args, **kwargs):
            access = get_access_token()
            if not access or (scope not in access.scopes and 'mcp:tools' not in access.scopes):
                raise ToolError('Insufficient permissions for this tool')
            try:
                return await tool(*args, **kwargs)
            except ToolError:
                raise
            except Exception as exc:
                # Neither inputs nor upstream error bodies belong in logs or tool responses.
                logger.warning('Tool %s failed (%s)', tool.__name__, type(exc).__name__)
                raise ToolError('MyTaskly could not complete this operation') from None

        return wrapper

    for tool in tools:
        mcp.tool()(enforce(tool))


register('categories:read', get_my_categories, show_categories_to_user, show_category_details)
register('categories:write', create_category, update_category)
register('tasks:read', get_tasks, get_task_stats, get_overdue_tasks, get_upcoming_tasks, show_tasks_to_user)
register('tasks:write', add_task, update_task, complete_task)
register('notes:read', get_notes, show_notes_to_user)
register('notes:write', create_note, update_note, delete_note)


async def _health_handler(request: Request) -> JSONResponse:
    return JSONResponse({'status': 'ok', 'server': settings.mcp_server_name})


mcp.custom_route('/health', methods=['GET'])(_health_handler)
mcp.custom_route('/.well-known/jwks.json', methods=['GET'])(jwks_endpoint)
mcp.custom_route('/.well-known/oauth-protected-resource', methods=['GET', 'OPTIONS'])(protected_resource_metadata)
mcp.custom_route('/.well-known/oauth-authorization-server', methods=['GET', 'OPTIONS'])(authorization_server_metadata)
mcp.custom_route('/oauth/register', methods=['POST', 'OPTIONS'])(dynamic_client_registration)
mcp.custom_route('/oauth/authorize', methods=['GET'])(authorize_get)
mcp.custom_route('/oauth/authorize', methods=['POST'])(authorize_post)
mcp.custom_route('/oauth/token', methods=['POST', 'OPTIONS'])(token_endpoint)
