# 🚀 Quick Start Guide

Get the MyTaskly MCP Server running in 5 minutes!

## Prerequisites

- Python 3.10 or higher and [uv](https://docs.astral.sh/uv/)
- MyTaskly FastAPI server running on `http://localhost:8080`
- The backend's `JWT_SECRET_KEY` and `API_KEY`

## Step 1: Install Dependencies

```bash
cd MyTaskly-mcp
uv sync --extra dev
```

Without uv: `python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`.

## Step 2: Configure Environment

```bash
cp .env.example .env
```

Then set at least:

```env
FASTAPI_BASE_URL=http://localhost:8080
FASTAPI_API_KEY=<the backend's API_KEY>
JWT_SECRET_KEY=<the backend's JWT_SECRET_KEY>
MCP_SERVER_URL=http://localhost:8000
```

⚠️ `JWT_SECRET_KEY` **must be the backend's `JWT_SECRET_KEY`** (not its `SECRET_KEY`). The backend
signs MCP tokens with `MCP_JWT_SECRET`, which defaults to `JWT_SECRET_KEY`: leave it unset or set it
to the same value. The server refuses to start with an empty or placeholder secret.

## Step 3: Start the MCP Server

```bash
uv run python main.py
```

The MCP endpoint is `http://localhost:8000/sse` (`HOST`/`PORT` change the address). It serves both
Streamable HTTP (`POST /sse`) and legacy SSE (`GET /sse` + `POST /messages/`).
`GET /health` needs no token.

## Step 4: Test It!

### Live smoke test

Creates and deletes a category, a task and a note for an existing user over both transports:

```bash
JWT_SECRET_KEY=<same secret> uv run python -m tests.manual_test --user-id 1 --url http://localhost:8000/sse
```

### From the backend

The backend mints the token itself with `create_mcp_jwt(user_id)` and connects with
`agents.mcp.MCPServerStreamableHttp` (or `MCPServerSse`):

```python
from agents.mcp import MCPServerStreamableHttp
from src.app.core.security import create_mcp_jwt

async with MCPServerStreamableHttp(
    name="MyTasklyMCP",
    params={"url": "http://localhost:8000/sse",
            "headers": {"Authorization": f"Bearer {create_mcp_jwt(user_id)}"}},
    cache_tools_list=True,
) as server:
    print([t.name for t in await server.list_tools()])
```

### Unit tests

```bash
uv run python -m pytest
```

They use an in-process fake backend, so no services are needed.

## Troubleshooting

### 401 "Invalid token"
- `JWT_SECRET_KEY` must equal the backend's `JWT_SECRET_KEY`
- The token needs `sub`, `exp`, `aud=mcp://mytaskly-mcp-server` and `iss=https://api.mytasklyapp.com`

### "MyTaskly API error 401/403"
- 403: `FASTAPI_API_KEY` does not match the backend's `API_KEY`
- 401: the backend rejects the user token the MCP minted (secret mismatch)

### "MyTaskly API unreachable"
- Make sure the backend is running and `FASTAPI_BASE_URL` is correct

## Need Help?

Check the full documentation in `README.md` and `ARCHITECTURE.md`.
