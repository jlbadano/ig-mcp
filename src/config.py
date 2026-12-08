"""
Configuration management for Instagram MCP Server.
"""

from enum import Enum
from pathlib import Path
from typing import List, Optional

from pydantic import ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings

from .security_utils import normalize_graph_base_url


class InstagramAuthMode(str, Enum):
    """Supported Instagram Platform authentication modes."""

    FACEBOOK_LOGIN = "facebook_login"
    INSTAGRAM_LOGIN = "instagram_login"


FACEBOOK_GRAPH_HOST = "https://graph.facebook.com"
INSTAGRAM_GRAPH_HOST = "https://graph.instagram.com"


class InstagramMCPSettings(BaseSettings):
    """Instagram MCP Server configuration settings."""

    model_config = ConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False
    )

    # Auth mode: facebook_login (Page-linked) or instagram_login (no Page)
    # Meta allows only one login type per Meta app — pick one app configuration.
    instagram_auth_mode: InstagramAuthMode = Field(
        InstagramAuthMode.FACEBOOK_LOGIN,
        description=(
            "Authentication mode: facebook_login (Page-linked Graph API) or "
            "instagram_login (Business Login for Instagram, no Page required)"
        ),
    )

    # Instagram API Configuration
    instagram_access_token: str = Field(..., description="Instagram access token")
    facebook_app_id: Optional[str] = Field(
        None, description="Facebook/Meta app ID (required for facebook_login)"
    )
    facebook_app_secret: Optional[str] = Field(
        None, description="Facebook/Meta app secret (required for facebook_login)"
    )
    instagram_business_account_id: Optional[str] = Field(
        None,
        description=(
            "Instagram professional account ID (Page-linked IG user id for "
            "facebook_login; also accepted as account id for instagram_login)"
        ),
    )
    instagram_user_id: Optional[str] = Field(
        None,
        description=(
            "Instagram professional account user id for instagram_login "
            "(from GET /me?fields=user_id). Alias of business account id."
        ),
    )

    # API Configuration
    instagram_api_version: str = Field("v19.0", description="Instagram API version")
    instagram_api_base_url: Optional[str] = Field(
        None,
        description=(
            "Instagram API base URL. Defaults to graph.facebook.com for "
            "facebook_login and graph.instagram.com for instagram_login."
        ),
    )

    # Rate Limiting Configuration
    rate_limit_requests_per_hour: int = Field(
        200, description="Rate limit requests per hour"
    )
    rate_limit_posts_per_day: int = Field(25, description="Rate limit posts per day")
    rate_limit_enable_backoff: bool = Field(
        True, description="Enable rate limit backoff"
    )

    # Logging Configuration
    log_level: str = Field("INFO", description="Log level")
    log_format: str = Field("json", description="Log format")
    log_file: Optional[str] = Field(
        "logs/instagram_mcp.log", description="Log file path"
    )

    # Cache Configuration
    cache_enabled: bool = Field(True, description="Enable caching")
    cache_ttl_seconds: int = Field(300, description="Cache TTL in seconds")
    redis_url: Optional[str] = Field(
        "redis://localhost:6379/0", description="Redis URL"
    )

    # Security Configuration
    enable_request_validation: bool = Field(
        True, description="Enable request validation"
    )
    max_request_size_mb: int = Field(10, description="Max request size in MB")
    allowed_image_formats: List[str] = Field(
        ["jpg", "jpeg", "png", "gif"], description="Allowed image formats"
    )
    allowed_video_formats: List[str] = Field(
        ["mp4", "mov"], description="Allowed video formats"
    )

    # Development Configuration
    debug_mode: bool = Field(False, description="Debug mode")
    mock_api_responses: bool = Field(False, description="Mock API responses")
    enable_metrics: bool = Field(True, description="Enable metrics")

    # MCP Server Configuration
    mcp_server_name: str = Field("instagram-mcp-server", description="MCP server name")
    mcp_server_version: str = Field("1.0.0", description="MCP server version")
    mcp_transport: str = Field(
        "stdio",
        description="MCP transport: stdio (default) or streamable_http",
    )
    mcp_http_host: str = Field(
        "127.0.0.1",
        description="Bind host for streamable_http (default loopback only)",
    )
    mcp_http_port: int = Field(8000, description="Bind port for streamable_http")
    mcp_http_path: str = Field("/mcp", description="URL path for streamable_http")
    mcp_http_allow_remote: bool = Field(
        False,
        description=(
            "Allow binding streamable_http to a non-loopback host. "
            "Requires MCP_HTTP_AUTH_TOKEN (and preferably a reverse proxy with TLS)."
        ),
    )
    mcp_http_auth_token: Optional[str] = Field(
        None,
        description=(
            "Shared bearer token required for Streamable HTTP requests. "
            "Mandatory when MCP_HTTP_ALLOW_REMOTE=true; recommended for loopback too."
        ),
    )

    # Optional: Database Configuration
    database_url: Optional[str] = Field(
        "sqlite:///instagram_mcp.db", description="Database URL"
    )
    database_echo: bool = Field(False, description="Database echo")

    # Optional: Webhook Configuration
    webhook_verify_token: Optional[str] = Field(
        None, description="Webhook verify token"
    )
    webhook_secret: Optional[str] = Field(None, description="Webhook secret")
    webhook_url: Optional[str] = Field(None, description="Webhook URL")

    @field_validator("instagram_auth_mode", mode="before")
    @classmethod
    def normalize_auth_mode(cls, v):
        """Normalize auth mode from env strings."""
        if isinstance(v, str):
            normalized = v.strip().lower().replace("-", "_")
            aliases = {
                "facebook": InstagramAuthMode.FACEBOOK_LOGIN.value,
                "fb": InstagramAuthMode.FACEBOOK_LOGIN.value,
                "instagram": InstagramAuthMode.INSTAGRAM_LOGIN.value,
                "ig": InstagramAuthMode.INSTAGRAM_LOGIN.value,
            }
            return aliases.get(normalized, normalized)
        return v

    @field_validator("allowed_image_formats", "allowed_video_formats", mode="before")
    @classmethod
    def parse_list_from_string(cls, v):
        """Parse comma-separated string into list."""
        if isinstance(v, str):
            return [item.strip() for item in v.split(",")]
        return v

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v):
        """Validate log level."""
        valid_levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        if v.upper() not in valid_levels:
            raise ValueError(f"Log level must be one of: {valid_levels}")
        return v.upper()

    @field_validator("log_format")
    @classmethod
    def validate_log_format(cls, v):
        """Validate log format."""
        valid_formats = ["json", "text"]
        if v.lower() not in valid_formats:
            raise ValueError(f"Log format must be one of: {valid_formats}")
        return v.lower()

    @field_validator("instagram_api_version")
    @classmethod
    def validate_api_version(cls, v):
        """Validate Instagram API version format."""
        if not v.startswith("v"):
            raise ValueError("API version must start with 'v' (e.g., 'v19.0')")
        return v

    @field_validator("instagram_api_base_url")
    @classmethod
    def validate_api_base_url(cls, v):
        """Allowlist Graph API hosts so tokens are never sent to arbitrary URLs."""
        if v is None or v == "":
            return None
        return normalize_graph_base_url(v)

    @field_validator("mcp_transport", mode="before")
    @classmethod
    def normalize_mcp_transport(cls, v):
        """Normalize transport aliases."""
        if isinstance(v, str):
            normalized = v.strip().lower().replace("-", "_")
            aliases = {
                "http": "streamable_http",
                "streamablehttp": "streamable_http",
                "sse": "streamable_http",
            }
            return aliases.get(normalized, normalized)
        return v

    @model_validator(mode="after")
    def validate_mcp_transport_settings(self):
        """Validate transport choice and HTTP bind safety."""
        allowed = {"stdio", "streamable_http"}
        if self.mcp_transport not in allowed:
            raise ValueError(
                f"mcp_transport must be one of {sorted(allowed)} "
                f"(got {self.mcp_transport!r})"
            )

        if self.mcp_transport == "streamable_http":
            loopback = {"127.0.0.1", "localhost", "::1"}
            if self.mcp_http_host not in loopback and not self.mcp_http_allow_remote:
                raise ValueError(
                    "streamable_http defaults to loopback only "
                    f"(got host={self.mcp_http_host!r}). Set "
                    "MCP_HTTP_ALLOW_REMOTE=true to bind elsewhere, and set "
                    "MCP_HTTP_AUTH_TOKEN (prefer TLS at a reverse proxy too)."
                )
            if self.mcp_http_allow_remote and self.mcp_http_host not in loopback:
                token = (self.mcp_http_auth_token or "").strip()
                if not token:
                    raise ValueError(
                        "MCP_HTTP_ALLOW_REMOTE=true requires MCP_HTTP_AUTH_TOKEN "
                        "(shared bearer secret). Do not expose Streamable HTTP bare."
                    )
            if not (1 <= self.mcp_http_port <= 65535):
                raise ValueError("mcp_http_port must be between 1 and 65535")
            if not self.mcp_http_path.startswith("/"):
                raise ValueError("mcp_http_path must start with '/'")

        return self

    @model_validator(mode="after")
    def validate_auth_mode_requirements(self):
        """Enforce credentials and default API host per auth mode."""
        if self.instagram_auth_mode == InstagramAuthMode.FACEBOOK_LOGIN:
            missing = []
            if not self.facebook_app_id:
                missing.append("FACEBOOK_APP_ID")
            if not self.facebook_app_secret:
                missing.append("FACEBOOK_APP_SECRET")
            if missing:
                raise ValueError(
                    "facebook_login requires "
                    + ", ".join(missing)
                    + ". Set INSTAGRAM_AUTH_MODE=instagram_login to use Instagram "
                    "Login without Facebook app credentials."
                )
            if not self.instagram_api_base_url:
                self.instagram_api_base_url = FACEBOOK_GRAPH_HOST
        else:
            # Instagram Login: Page linking not required; app id/secret optional
            # unless token exchange tools are used later.
            if not self.instagram_api_base_url:
                self.instagram_api_base_url = INSTAGRAM_GRAPH_HOST
            # Prefer explicit user id into the shared account id slot when only
            # INSTAGRAM_USER_ID is set.
            if not self.instagram_business_account_id and self.instagram_user_id:
                self.instagram_business_account_id = self.instagram_user_id

        return self

    @property
    def is_instagram_login(self) -> bool:
        """Return True when using Instagram API with Instagram Login."""
        return self.instagram_auth_mode == InstagramAuthMode.INSTAGRAM_LOGIN

    @property
    def is_facebook_login(self) -> bool:
        """Return True when using Instagram API with Facebook Login."""
        return self.instagram_auth_mode == InstagramAuthMode.FACEBOOK_LOGIN

    @property
    def configured_account_id(self) -> Optional[str]:
        """Return the configured Instagram professional account id, if any."""
        return self.instagram_business_account_id or self.instagram_user_id

    @property
    def instagram_api_url(self) -> str:
        """Get the full Instagram API URL."""
        base = self.instagram_api_base_url or (
            INSTAGRAM_GRAPH_HOST if self.is_instagram_login else FACEBOOK_GRAPH_HOST
        )
        return f"{base}/{self.instagram_api_version}"

    @property
    def log_file_path(self) -> Optional[Path]:
        """Get log file path as Path object."""
        if self.log_file:
            path = Path(self.log_file)
            # Create directory if it doesn't exist
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        return None

    @property
    def max_request_size_bytes(self) -> int:
        """Get max request size in bytes."""
        return self.max_request_size_mb * 1024 * 1024


# Global settings instance - will be None until first access
_settings: Optional[InstagramMCPSettings] = None


def get_settings() -> InstagramMCPSettings:
    """Get the global settings instance."""
    global _settings
    if _settings is None:
        _settings = InstagramMCPSettings()
    return _settings


def reload_settings() -> InstagramMCPSettings:
    """Reload settings from environment variables."""
    global _settings
    _settings = InstagramMCPSettings()
    return _settings
