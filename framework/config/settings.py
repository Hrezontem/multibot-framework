"""Centralized Pydantic Settings models for core infrastructure and bots."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote_plus

from pydantic import Field, PrivateAttr, SecretStr, field_validator, model_validator

from framework.config.base import EnvSettingsBase
from framework.network.proxy import ProxyMode, ProxySettings, validate_proxy_url


class AppSettings(EnvSettingsBase):
    """Application-level runtime settings."""

    app_name: str = "multibot"
    app_env: Literal["dev", "prod", "test"] = "dev"
    shutdown_timeout: float = Field(default=15.0, gt=0.0)
    db_wait_timeout: float = Field(default=30.0, ge=0.0)
    db_wait_interval: float = Field(default=2.0, gt=0.0)
    _legacy_telegram_proxy: str | None = PrivateAttr(default=None)

    def __init__(self, **values: Any) -> None:
        has_legacy = "telegram_proxy" in values
        legacy_raw = values.pop("telegram_proxy", None)
        super().__init__(**values)
        if has_legacy:
            warnings.warn(
                "AppSettings(telegram_proxy=...) is deprecated; "
                "configure ProxySettings(telegram_proxy=...) in SettingsBundle.proxy instead",
                DeprecationWarning,
                stacklevel=2,
            )
            self._legacy_telegram_proxy = validate_proxy_url(legacy_raw, label="TELEGRAM_PROXY")

    @property
    def telegram_proxy(self) -> str | None:
        """Deprecated accessor kept for backward compatibility with legacy callers."""
        return self._legacy_telegram_proxy


class DatabaseSettings(EnvSettingsBase):
    """PostgreSQL connection and SQLAlchemy pool settings."""

    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)
    postgres_user: str = "multibot"
    postgres_password: SecretStr
    postgres_db: str = "multibot"
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    db_echo: bool = False

    @property
    def async_dsn(self) -> str:
        """Build an asyncpg-compatible SQLAlchemy connection URL."""
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password.get_secret_value())
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


class LoggingSettings(EnvSettingsBase):
    """Centralized logging configuration."""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["console", "json"] = "console"
    log_bot_filter: str | None = None

    @property
    def bot_filter_set(self) -> set[str]:
        """Return normalized set of allowed bot names, or empty set when unfiltered."""
        if not self.log_bot_filter:
            return set()
        return {item.strip() for item in self.log_bot_filter.split(",") if item.strip()}


class BotSettingsBase(EnvSettingsBase):
    """Base settings class inherited by individual bot configurations.

    Subclasses set ``model_config = SettingsConfigDict(env_prefix="BOT_<NAME>_", ...)``.
    """

    enabled: bool = True
    token: SecretStr | None = None
    proxy: str | None = None

    @field_validator("proxy", mode="before")
    @classmethod
    def _validate_bot_proxy(cls, value: object) -> str | None:
        return validate_proxy_url(value, label="Bot proxy URL")

    @model_validator(mode="after")
    def _validate_enabled_token(self) -> BotSettingsBase:
        if self.enabled:
            raw = self.token.get_secret_value().strip() if self.token else ""
            if not raw:
                raise ValueError("Bot token must be provided and non-empty when enabled=True")
        return self


@dataclass(frozen=True, slots=True)
class SettingsBundle:
    """Aggregated core infrastructure settings."""

    app: AppSettings
    database: DatabaseSettings
    logging: LoggingSettings
    proxy: ProxySettings | None = None

    def __post_init__(self) -> None:
        if self.proxy is None:
            legacy = self.app.telegram_proxy
            resolved = (
                ProxySettings(
                    _env_file=None,
                    telegram_proxy_mode=ProxyMode.GLOBAL,
                    telegram_proxy=legacy,
                )
                if legacy is not None
                else ProxySettings(_env_file=None)
            )
            object.__setattr__(self, "proxy", resolved)


def load_settings() -> SettingsBundle:
    """Load and validate core application, database, logging, and proxy settings."""
    return SettingsBundle(
        app=AppSettings(),
        database=DatabaseSettings(),
        logging=LoggingSettings(),
        proxy=ProxySettings(),
    )
