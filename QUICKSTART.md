# Quick start

1. Run `uv sync --locked --extra dev`.
2. Copy `.env.example` to `.env` and set the URL and credentials for a local MyTaskly API. Use test keys and data.
3. Run `uv run python main.py`. Check `http://localhost:8000/health` for liveness.
4. In your client, select **Streamable HTTP** and connect to `http://localhost:8000/sse`. Follow the OAuth sign-in or configure a bearer token from the local API.

Run `uv run pytest` to verify authentication, OAuth and tool schemas offline. See the [README](./README.md) for the full configuration and supported tools.
