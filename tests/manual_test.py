"""Manual smoke test against a RUNNING MCP server and backend (not collected by pytest).

It mints an MCP token like the backend's create_mcp_jwt(), connects with a real MCP
client over both transports served on /sse (Streamable HTTP and legacy SSE) and
creates, reads, updates and deletes a category, a task and a note.

Usage:
    JWT_SECRET_KEY=... python -m tests.manual_test --user-id 6 --url http://localhost:8001/sse

The user must exist on the backend (POST /auth/register returns its user_id).
"""

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import jwt
from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport


def mint_token(user_id: int, secret: str) -> str:
    """Same claims as the backend's create_mcp_jwt()."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "aud": "mcp://mytaskly-mcp-server",
        "iss": "https://api.mytasklyapp.com",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
        "scope": "tasks:read tasks:write categories:read categories:write notes:read notes:write",
    }
    return jwt.encode(payload, secret, algorithm="HS256")


async def call(client: Client, name: str, args: dict | None = None) -> dict:
    result = await client.call_tool(name, args or {}, raise_on_error=False)
    if result.is_error:
        raise RuntimeError(f"{name} failed: {result.content[0].text}")
    data = result.structured_content
    print(f"   OK {name}: {json.dumps(data, ensure_ascii=False)[:160]}")
    return data


async def smoke(transport_name: str, transport) -> None:
    print(f"\n== {transport_name}")
    async with Client(transport) as client:
        tools = await client.list_tools()
        print(f"   {len(tools)} tools")
        stamp = datetime.now().strftime("%H%M%S")
        category = await call(client, "create_category", {"name": f"Smoke {transport_name} {stamp}"})
        category_id = category["category_id"]
        await call(client, "update_category", {"category_id": category_id, "new_description": "smoke test"})
        due = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d 09:00:00")
        task = await call(client, "add_task", {
            "title": "Smoke task", "category_name": f"Smoke {transport_name} {stamp}", "end_time": due,
        })
        task_id = task["task_id"]
        await call(client, "get_tasks", {"task_id": task_id})
        await call(client, "update_task", {"task_id": task_id, "priority": "Alta"})
        await call(client, "get_upcoming_tasks", {"days": 1})
        await call(client, "get_task_stats")
        note = await call(client, "create_note", {"title": "Smoke note", "color": "verde"})
        await call(client, "update_note", {"note_id": note["note_id"], "position_x": "10", "position_y": "20"})
        await call(client, "delete_note", {"note_id": note["note_id"]})
        await call(client, "delete_task", {"task_id": task_id})
        await call(client, "delete_category", {"category_id": category_id})


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user-id", type=int, required=True)
    parser.add_argument("--url", default="http://localhost:8000/sse")
    args = parser.parse_args()

    secret = os.getenv("JWT_SECRET_KEY")
    if not secret:
        parser.error("set JWT_SECRET_KEY to the backend MCP_JWT_SECRET")
    headers = {"Authorization": f"Bearer {mint_token(args.user_id, secret)}"}

    await smoke("streamable-http", StreamableHttpTransport(args.url, headers=headers))
    await smoke("legacy-sse", SSETransport(args.url, headers=headers))
    print("\nAll smoke tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
