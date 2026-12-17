#!/usr/bin/env python
"""
Run the MyTaskly MCP server with all registered tools.

Usage:
    python main.py              # HTTP server on $HOST:$PORT (default 0.0.0.0:8000)

The MCP endpoint is /sse and speaks both MCP HTTP transports:
- Streamable HTTP (POST /sse): claude.ai, Claude Code, Cursor,
  agents.mcp.MCPServerStreamableHttp;
- legacy HTTP+SSE (GET /sse + POST /messages/): agents.mcp.MCPServerSse.
See src/core/app.py for the routing rules.
"""

import os
import sys
import logging

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

try:
    import uvicorn

    from src.config import settings
    from src.core.app import create_app
    logger.info("Successfully imported server and settings")
except Exception:
    logger.exception("Failed to import modules")
    sys.exit(1)


if __name__ == "__main__":
    problems = settings.security_problems()
    for problem in problems:
        logger.error("Configuration error: %s", problem)
    if not settings.jwt_secret_configured:
        # Refuse to start: without the shared secret no backend token can be verified,
        # and a well-known default secret would let anyone impersonate any user.
        sys.exit(1)

    try:
        # Get port from environment variable (Railway sets this)
        port = int(os.getenv("PORT", 8000))
        host = os.getenv("HOST", "0.0.0.0")

        logger.info("Configuration loaded:")
        logger.info(f"  - Host: {host}")
        logger.info(f"  - Port: {port}")
        logger.info(f"  - FastAPI URL: {settings.fastapi_base_url}")
        logger.info(f"  - Public URL: {settings.mcp_server_url}")
        logger.info(f"  - MCP Server: {settings.mcp_server_name} v{settings.mcp_server_version}")
        logger.info(
            f"Starting MCP server on {host}:{port}: Streamable HTTP (POST /sse) "
            "and legacy SSE (GET /sse + POST /messages/)"
        )

        # Same uvicorn options FastMCP uses in mcp.run(transport="http").
        uvicorn.run(
            create_app(),
            host=host,
            port=port,
            log_level=settings.log_level.lower(),
            lifespan="on",
            timeout_graceful_shutdown=2,
        )
    except Exception as e:
        logger.error(f"Failed to start server: {e}", exc_info=True)
        sys.exit(1)
