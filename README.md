# MyTaskly MCP Server

MyTaskly’s Model Context Protocol server exposes task, category and note tools backed by the FastAPI API. **The endpoint is `/sse`, but the transport is Streamable HTTP**, not the old GET/SSE transport. An HTTP connection may still deliver individual responses as SSE frames.

## Run locally

```sh
uv sync --locked --extra dev
cp .env.example .env
uv run python main.py
curl http://localhost:8000/health
uv run pytest
```

The automated tests use local ASGI clients and mocked data; they do not use live users, OpenAI or a production API. Complete tool calls require a configured MyTaskly API. Health is a liveness check and does not check the backend or any credential.

## Environment and keys

| Name | Used for |
| --- | --- |
| `MCP_SERVER_URL` | Public base URL (for example `https://mcp.example.com`), **without** `/sse`. This is the issuer advertised by OAuth discovery. |
| `FASTAPI_BASE_URL` | Base URL of the MyTaskly FastAPI backend. |
| `FASTAPI_API_KEY` | Backend `API_KEY`, if the backend requires it. |
| `FASTAPI_JWT_SECRET_KEY` | Backend `SECRET_KEY`; signs the short-lived access tokens MCP uses to perform actions as the authenticated user. |
| `JWT_SECRET_KEY` | The API's `MCP_JWT_SECRET`; verifies inbound service JWTs. Separate it from `FASTAPI_JWT_SECRET_KEY`. Older deployments can use one key until both sides are configured. |
| `JWT_ISSUER`, `MCP_AUDIENCE` | Expected issuer and audience of the API's service JWTs. |
| `HOST`, `PORT` | Bind address and port (defaults `0.0.0.0:8000`). |

For a coordinated upgrade, update the FastAPI backend first: it must recognize the explicit `user_id` token subject used by this MCP server. Do not use publicly known keys or commit environment files. Any previously exposed credential should be rotated separately.

## Clients and tools

- Interactive clients: choose Streamable HTTP and use `https://<host>/sse`. The server advertises OAuth discovery, requires PKCE (`S256`) and returns scoped bearer JWTs. Complete the login on the MyTaskly authorization page.
- Server clients: send `Authorization: Bearer …` with the matching issuer, audience, expiry and required tool scopes.
- Task tools: `get_tasks`, `get_task_stats`, `get_overdue_tasks`, `get_upcoming_tasks`, `add_task`, `update_task`, `complete_task`, `show_tasks_to_user`.
- Category tools: `get_my_categories`, `create_category`, `update_category`, `show_categories_to_user`, `show_category_details`.
- Note tools: `get_notes`, `create_note`, `update_note`, `delete_note`, `show_notes_to_user`.

Use `get_*` for lookups and `show_*` to request native app widgets. Task times are interpreted in the user’s timezone by the backend.

OAuth registrations, pending authorization codes and the OAuth signing key are currently process-local. Use one replica for interactive OAuth until persistent shared state is configured. Restarts invalidate tokens and registrations issued by that process.
