"""External end-to-end tests: real LLM (OpenAI Agents SDK) + a deployed MCP server.

They need network access, OPENAI_API_KEY and the MCP JWT secret, so they are opt-in:

    MYTASKLY_E2E=1 MCP_E2E_URL=https://mcp.example.com/sse MCP_JWT_SECRET=... \
    OPENAI_API_KEY=... python -m pytest tests/external -s
"""

import os

if os.getenv("MYTASKLY_E2E") != "1":
    collect_ignore_glob = ["test_*.py"]
