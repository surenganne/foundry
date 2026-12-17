"""Settings, read from environment variables."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# libpq `sslmode` values asyncpg understands as its `ssl` argument
_SSL_MODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


def to_async_dsn(url: str) -> str:
    """postgresql://… (libpq style) -> postgresql+asyncpg://… understood by SQLAlchemy.

    Only `sslmode` survives (as `ssl`). Non-libpq options (schema, connection_limit, pgbouncer, …) and libpq options
    asyncpg rejects are dropped on purpose: passing them through would crash at connect time.
    """
    parts = urlsplit(url)
    if parts.scheme not in {"postgresql", "postgres", "postgresql+asyncpg"}:
        raise ValueError(f"unsupported database scheme: {parts.scheme!r}")
    query = dict(parse_qsl(parts.query))
    keep: dict[str, str] = {}
    if query.get("sslmode") in _SSL_MODES:
        keep["ssl"] = query["sslmode"]
    return urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(keep), ""))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=True)

    DATABASE_URL: SecretStr | None = None
    DB_HOST: str | None = None
    DB_PORT: int = 5432
    DB_NAME: str | None = None
    DB_USERNAME: str | None = None
    DB_PASSWORD: SecretStr | None = None

    NEXTAUTH_URL: str | None = None
    NEXTAUTH_SECRET: SecretStr | None = None  # name kept: it signs the JWTs users already hold
    SUPER_ADMIN_EMAIL: str | None = None
    SUPER_ADMIN_PASSWORD_HASH: SecretStr | None = None
    DEFAULT_USER: str | None = None
    DEFAULT_PASSWORD: SecretStr | None = None

    REDIS_URL: SecretStr | None = None
    REDIS_HOST: str | None = None
    REDIS_PORT: int = 6379
    REDIS_USERNAME: str | None = None
    REDIS_PASSWORD: SecretStr | None = None

    COOKIE_SECURE: str | None = None  # only the literal "false" disables Secure cookies in production
    LOG_LEVEL: str = "info"
    AUTH_TRUST_PROXY: str | None = None  # only the literal "true" trusts X-Forwarded-For
    AUTH_TRUST_PROXY_HOPS: str | None = None  # integer 1..16, default 1
    NODE_ENV: str = "production"  # only "development" exposes raw 500 messages
    MAX_REQUEST_BODY_BYTES: int = 16 * 1024 * 1024  # larger request bodies get 413; 0 disables the limit
    DB_STATEMENT_TIMEOUT_MS: int = 30_000  # server-side cap per statement; 0 disables it
    DB_POOL_SIZE: int = 10  # connections kept per API process
    DB_MAX_OVERFLOW: int = 5  # extra connections allowed under burst
    FOUNDRY_API_DOCS: bool = False  # /api/docs + /api/openapi.json are off unless explicitly enabled

    # Connectors (docs/CONNECTORS.md). Without a valid INTEGRATIONS_ENCRYPTION_KEY the feature reports "not configured",
    # refuses to store credentials and the worker does not start; there is no plaintext fallback.
    INTEGRATIONS_ENCRYPTION_KEY: SecretStr | None = None  # urlsafe base64 of 32 random bytes
    PUBLIC_BASE_URL: str | None = None  # externally reachable origin for webhook / OAuth callback URLs
    INTEGRATIONS_POLL_INTERVAL_SECONDS: int = 300
    INTEGRATIONS_WORKER_INTERVAL_SECONDS: float = 5.0
    LINEAR_CLIENT_ID: str | None = None
    LINEAR_CLIENT_SECRET: SecretStr | None = None
    JIRA_CLIENT_ID: str | None = None  # Atlassian OAuth 2.0 (3LO) app
    JIRA_CLIENT_SECRET: SecretStr | None = None
    ASANA_CLIENT_ID: str | None = None
    ASANA_CLIENT_SECRET: SecretStr | None = None
    MONDAY_CLIENT_ID: str | None = None
    MONDAY_CLIENT_SECRET: SecretStr | None = None

    @property
    def cookie_secure(self) -> bool:
        return self.NODE_ENV == "production" and self.COOKIE_SECURE != "false"

    @property
    def is_development(self) -> bool:
        return self.NODE_ENV == "development"

    @property
    def public_base_url(self) -> str | None:
        """Origin for webhook / OAuth callback URLs: PUBLIC_BASE_URL, else NEXTAUTH_URL (no trailing slash)."""
        value = (self.PUBLIC_BASE_URL or self.NEXTAUTH_URL or "").strip().rstrip("/")
        return value or None

    def oauth_app(self, provider: str) -> tuple[str, str] | None:
        """(client_id, client_secret) when the operator registered an OAuth app for `provider`, else None."""
        client_id: str | None = getattr(self, f"{provider.upper()}_CLIENT_ID", None)
        secret: SecretStr | None = getattr(self, f"{provider.upper()}_CLIENT_SECRET", None)
        if client_id and secret is not None and secret.get_secret_value():
            return client_id, secret.get_secret_value()
        return None

    @property
    def database_dsn(self) -> SecretStr | None:
        """Async SQLAlchemy DSN. DATABASE_URL wins; otherwise assembled from DB_* (credentials percent-encoded)."""
        if self.DATABASE_URL is not None:
            return SecretStr(to_async_dsn(self.DATABASE_URL.get_secret_value()))
        if self.DB_HOST and self.DB_NAME and self.DB_USERNAME and self.DB_PASSWORD is not None:
            user = quote(self.DB_USERNAME, safe="")
            password = quote(self.DB_PASSWORD.get_secret_value(), safe="")
            return SecretStr(f"postgresql+asyncpg://{user}:{password}@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}")
        return None


@lru_cache
def get_settings() -> Settings:
    return Settings()
