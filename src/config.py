"""Configuration management for MyTaskly MCP Server."""

from pydantic_settings import BaseSettings, SettingsConfigDict

# Placeholder values shipped in docs/.env.example: never acceptable as real secrets.
_PLACEHOLDER_SECRETS = {
    "",
    "change-this-secret-key-in-production",
    "your_jwt_secret_key_here",
    "your-secret-key-here",
}


class Settings(BaseSettings):
    """MCP Server settings loaded from environment variables."""

    # FastAPI Server Configuration
    fastapi_base_url: str = "http://localhost:8080"
    # No default: the backend rejects requests without its real API key anyway.
    fastapi_api_key: str = ""

    # JWT Configuration (MUST match FastAPI server).
    # This secret is used both to verify the HS256 MCP tokens minted by the backend
    # (backend MCP_JWT_SECRET, which defaults to its JWT_SECRET_KEY) and to sign the
    # per-user access tokens this server sends to the backend. No default on purpose:
    # a well-known default would let anyone mint tokens for any user.
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "https://api.mytasklyapp.com"
    mcp_audience: str = "mcp://mytaskly-mcp-server"

    # MCP Server Configuration
    mcp_server_name: str = "MyTaskly MCP Server"
    mcp_server_version: str = "0.1.1"
    # Public URL of this MCP server (used in OAuth discovery metadata).
    # In production set MCP_SERVER_URL=https://your-railway-domain.up.railway.app
    mcp_server_url: str = "http://localhost:8000"

    # Logging
    log_level: str = "INFO"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def jwt_secret_configured(self) -> bool:
        """True when JWT_SECRET_KEY is set to a non-placeholder value."""
        return self.jwt_secret_key.strip() not in _PLACEHOLDER_SECRETS

    def security_problems(self) -> list[str]:
        """Return configuration problems that make the server unsafe or unusable."""
        problems = []
        if not self.jwt_secret_configured:
            problems.append(
                "JWT_SECRET_KEY is missing or a placeholder: set it to the backend's "
                "MCP_JWT_SECRET (defaults to the backend JWT_SECRET_KEY)."
            )
        if not self.fastapi_api_key:
            problems.append("FASTAPI_API_KEY is missing: backend calls will be rejected.")
        return problems


# Global settings instance
settings = Settings()
