# MyTaskly MCP - Architecture Documentation

## Overview

This MCP (Model Context Protocol) server provides external access to MyTaskly's functionality through HTTP requests to the FastAPI backend, instead of direct database queries.

## Project Structure

```
MyTaskly-mcp/
├── src/
│   ├── core/                      # Core MCP server
│   │   ├── __init__.py
│   │   ├── app.py                # ASGI app: /sse -> Streamable HTTP or legacy SSE
│   │   └── server.py             # FastMCP instance, token verifier & tool registration
│   │
│   ├── client/                    # HTTP client layer
│   │   ├── __init__.py
│   │   ├── base.py               # Shared httpx client, BackendError, user token minting
│   │   ├── categories.py         # Category API endpoints
│   │   ├── tasks.py              # Task API endpoints
│   │   ├── notes.py              # Note API endpoints
│   │   ├── users.py              # User time zone (cached)
│   │   └── health.py             # Health check endpoint
│   │
│   ├── tools/                     # MCP tools (business logic)
│   │   ├── __init__.py
│   │   ├── categories.py         # Category tools (6)
│   │   ├── tasks.py              # Task tools (9)
│   │   ├── notes.py              # Note tools (5)
│   │   ├── meta.py               # add_multiple_tasks
│   │   └── health.py             # Health check tool (not registered)
│   │
│   ├── formatters/                # Response formatters
│   │   ├── __init__.py
│   │   └── tasks.py              # Task formatting for React Native UI
│   │
│   ├── utils/dates.py             # Time zone helpers (local <-> UTC)
│   ├── auth.py                    # JWT authentication
│   ├── oauth.py                   # OAuth 2.1 authorization server (claude.ai, Claude Code)
│   └── config.py                  # Configuration settings
│
├── tests/                         # Test suite (fake backend, no services needed)
├── main.py                        # Main entry point (uvicorn)
├── pyproject.toml                 # Project configuration
└── uv.lock                        # Locked dependencies
```

## Layer Responsibilities

### 1. Client Layer (`src/client/`)

**Purpose:** Handle HTTP communication with FastAPI server

**Responsibilities:**
- JWT token generation for user authentication
- HTTP request execution (GET, POST, PUT, DELETE)
- Error handling for network issues
- Response parsing

**Example:**
```python
# src/client/tasks.py
class TaskClient(BaseClient):
    async def get_tasks(self, user_id, filters...):
        token = await self._get_user_token(user_id)
        return await self._get("/tasks/", token, params=filters)
```

### 2. Tools Layer (`src/tools/`)

**Purpose:** MCP tool definitions with business logic

**Responsibilities:**
- JWT authentication verification (from MCP client)
- Input validation
- Calling appropriate client methods
- Response formatting
- Error handling and user-friendly messages

**Example:**
```python
# src/tools/tasks.py
async def get_tasks(ctx: Context, filters...) -> Dict[str, Any]:
    """Get tasks with authentication and formatting."""
    user_id = authenticate_from_context(ctx)  # Auth
    tasks = await task_client.get_tasks(user_id, filters)  # HTTP call
    return format_tasks_for_ui(tasks)  # Formatting
```

### 3. Formatters Layer (`src/formatters/`)

**Purpose:** Transform API responses for specific UI frameworks

**Responsibilities:**
- Format dates for Italian locale
- Add color codes for priorities/categories
- Calculate summary statistics
- Generate voice-friendly summaries for TTS
- Create UI hints for mobile rendering

**Example:**
```python
# src/formatters/tasks.py
def format_tasks_for_ui(tasks):
    return {
        "type": "task_list",
        "tasks": [format_task(t) for t in tasks],
        "summary": calculate_stats(tasks),
        "voice_summary": generate_voice_summary(tasks),
        "ui_hints": {...}
    }
```

### 4. Core Layer (`src/core/`)

**Purpose:** MCP server instance and tool registration

**Responsibilities:**
- Create FastMCP server instance
- Register all tools from tools/ modules
- Server configuration

## Available Tools (21 Total)

### Category Tools (6)
1. **get_my_categories** - Get all user categories
2. **create_category** - Create new category (refuses case-insensitive duplicates)
3. **update_category** - Update category name/description by ID
4. **delete_category** - Delete a category and all its tasks
5. **show_categories_to_user** - Show the category list in the app UI
6. **show_category_details** - Show one category in the app UI

### Task Tools (9)
7. **get_tasks** - Get tasks with filters (id, category, priority, status, title)
8. **add_task** - Create new task with smart category handling
9. **update_task** - Update task fields
10. **complete_task** - Quick shortcut to mark as completed
11. **delete_task** - Delete a task
12. **get_task_stats** - Statistics by status, priority and category, overdue count, completion rate
13. **get_overdue_tasks** - Open tasks past their due date
14. **get_upcoming_tasks** - Open tasks due in the next N days (user's calendar days)
15. **show_tasks_to_user** - Show tasks in the app UI

### Note Tools (5)
16. **get_notes** - Get all user notes
17. **create_note** - Create new note (post-it style)
18. **update_note** - Update note text/position/color
19. **delete_note** - Delete a note
20. **show_notes_to_user** - Show notes in the app UI

### Batch Tools (1)
21. **add_multiple_tasks** - Bulk create tasks

`health_check` exists in `src/tools/health.py` but is not registered; use `GET /health`.

## Authentication Flow

```
1. The backend (chat/voice/Telegram) mints an MCP JWT with create_mcp_jwt(user_id)
   (HS256, aud=mcp://mytaskly-mcp-server, iss=https://api.mytasklyapp.com);
   claude.ai / Claude Code get an RS256 token from this server's OAuth flow instead.
2. The MCP client sends it as "Authorization: Bearer <token>" on every request to /sse
3. The transport verifies it once (MCPTokenVerifier) -> 401 if invalid
4. Tools read the user id from the verified token (authenticate_from_context)
5. The MCP client mints a short-lived backend token {"sub": user_id, "type": "access"}
   and calls the FastAPI endpoint with it plus X-API-Key
6. FastAPI validates the token, executes the operation and returns data
7. The MCP tool shapes the response and returns it to the model
```

**Two JWT Tokens:**
- **MCP Token:** Authenticates the MCP client (issued by the backend or by the OAuth flow)
- **FastAPI Token:** Authenticates with backend (generated by MCP client)

## Adding New Tools

### 1. Add HTTP Client Method

```python
# src/client/tasks.py
async def new_operation(self, user_id: int, params...) -> Dict[str, Any]:
    """Call new FastAPI endpoint."""
    token = await self._get_user_token(user_id)
    return await self._post("/new-endpoint", token, json={...})
```

### 2. Add MCP Tool

```python
# src/tools/tasks.py
async def new_tool(ctx: Context, params...) -> Dict[str, Any]:
    """Tool documentation here."""
    user_id = authenticate_from_context(ctx)
    result = await task_client.new_operation(user_id, params)
    return format_response(result)
```

### 3. Register Tool

```python
# src/core/server.py
from src.tools.tasks import new_tool
mcp.tool()(log_tool(new_tool))
```

## Configuration

**Environment Variables** (`.env`):
```env
FASTAPI_BASE_URL=http://localhost:8080
FASTAPI_API_KEY=your_api_key_here
# Must equal the backend's JWT_SECRET_KEY (and MCP_JWT_SECRET, if the backend sets it).
JWT_SECRET_KEY=your_mcp_jwt_secret
# Must match the "aud" the backend puts in MCP tokens (create_mcp_jwt).
MCP_AUDIENCE=mcp://mytaskly-mcp-server
JWT_ISSUER=https://api.mytasklyapp.com
MCP_SERVER_URL=http://localhost:8000
LOG_LEVEL=INFO
```

## Running the Server

```bash
# Install dependencies
uv sync --extra dev

# Run the MCP server: http://HOST:PORT/sse (Streamable HTTP and legacy SSE)
uv run python main.py
```

## Testing

```bash
# Run all tests
pytest tests/ -v

# Run specific test module
pytest tests/test_auth.py -v

# Live smoke test against a running server and backend
JWT_SECRET_KEY=... python -m tests.manual_test --user-id 1 --url http://localhost:8000/sse
```

## Benefits of This Architecture

### Scalability
- Each module is small (~200-300 lines max)
- Easy to add new features without touching existing code
- Clear separation of concerns

### Maintainability
- Changes to HTTP client don't affect tool logic
- Changes to formatting don't affect HTTP calls
- Each layer can be tested independently

### Testability
- Mock HTTP responses to test tools
- Mock client to test formatters
- Unit test each component in isolation

### Readability
- Clear file organization by domain (categories, tasks, notes)
- Each file has a single responsibility
- Easy to find and understand code

## Migration from Old Structure

**Old:** All logic in `src/server.py` (240 lines) and `src/client.py` (170 lines)

**New:**
- `src/client/` - 5 files (base + 4 domains)
- `src/tools/` - 5 files (4 domains + health)
- `src/formatters/` - 1 file
- `src/core/` - 1 file (server registration)

**Total:** Much more organized, maintainable, and scalable!
