# Deploying the MCP service

The Docker image installs the pinned `uv.lock` dependencies and starts `python main.py`. The TCP port is taken from `PORT` (default `8000`). Use HTTPS at the public proxy and direct health probes to `/health`.

Set `MCP_SERVER_URL` to the exact public origin **without `/sse`**. Point MCP clients and the MyTaskly API at `<public-origin>/sse` using **Streamable HTTP**. Keep `FASTAPI_API_KEY`, `FASTAPI_JWT_SECRET_KEY` and `JWT_SECRET_KEY` in environment secrets, and follow the [README](./README.md) for their counterpart on the FastAPI side.

Update the API before MCP when rolling out the explicit upstream token subject. Run `uv sync --locked --extra dev && uv run pytest` first. Keep interactive OAuth on one replica: its RSA signing key, client registrations and authorization codes are held in memory. Do not reuse or publish a development token.
