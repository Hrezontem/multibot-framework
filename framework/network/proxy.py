"""Proxy configuration, mode selection, URL validation, and credential masking."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse, urlunparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource

from framework.config.base import EnvSettingsBase

_ALLOWED_PROXY_SCHEMES = frozenset({"http", "socks4", "socks5"})
_PROXY_CREDS_RE = re.compile(
    r"((?:https?|socks[45])://)([^:/@\s]+)(?::([^@/\s]*))?@",
    re.IGNORECASE,
)


class ProxyMode(StrEnum):
    """Supported network routing modes for Telegram Bot API sessions."""

    DIRECT = "direct"
    GLOBAL = "global"
    PER_BOT = "per_bot"


def mask_proxy_url(proxy: str | None) -> str | None:
    """Mask embedded credentials in a proxy URL before logging or reporting errors."""
    if proxy is None:
        return None
    return _PROXY_CREDS_RE.sub(lambda m: f"{m.group(1)}***:***@", proxy)


def sanitize_proxy_credentials(text: str) -> str:
    """Mask any proxy URL credentials embedded inside arbitrary error or log text."""
    return _PROXY_CREDS_RE.sub(lambda m: f"{m.group(1)}***:***@", text)


def validate_proxy_url(value: object, *, label: str = "Proxy URL") -> str | None:
    """Validate and normalize a proxy URL without making any network requests.

    Empty or whitespace-only strings normalize to ``None``.
    """
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_PROXY_SCHEMES or not parsed.hostname:
        raise ValueError(
            f"{label} must be a valid URL with scheme http/socks4/socks5 and host"
        )
    # Force port validation (urlparse raises ValueError on invalid port).
    _ = parsed.port
    _ = urlunparse(parsed)
    return cleaned


def normalize_bot_name(bot_name: str) -> str:
    """Normalize bot name for consistent dictionary and env-var lookups."""
    return bot_name.strip().lower().replace("-", "_")


def bot_proxy_env_var(bot_name: str) -> str:
    """Return the environment variable name for a bot's individual proxy."""
    return f"{normalize_bot_name(bot_name).upper()}_PROXY"


def extract_bot_proxy(explicit_proxy: str | None, config: object | None) -> str | None:
    """Extract per-bot proxy from explicit parameter or bot config object."""
    if explicit_proxy is not None:
        return explicit_proxy
    cfg_proxy = getattr(config, "proxy", None)
    return cfg_proxy if isinstance(cfg_proxy, str) else None


class _DynamicBotProxySource(PydanticBaseSettingsSource):
    """Collects ``*_PROXY`` entries from Pydantic Settings env and dotenv sources."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
    ) -> None:
        super().__init__(settings_cls)
        self._env_settings = env_settings
        self._dotenv_settings = dotenv_settings

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        collected: dict[str, str | None] = {}
        for source in (self._dotenv_settings, self._env_settings):
            raw_vars = getattr(source, "env_vars", None)
            if not isinstance(raw_vars, Mapping):
                continue
            for key, val in raw_vars.items():
                upper_key = str(key).upper()
                if upper_key.endswith("_PROXY"):
                    collected[upper_key] = val if val is None else str(val)
        return {"env_bot_proxies_raw": collected}


class ProxySettings(EnvSettingsBase):
    """Pydantic Settings for centralized and per-bot Telegram proxy configuration."""

    telegram_proxy_mode: ProxyMode = ProxyMode.GLOBAL
    telegram_proxy: str | None = None
    per_bot_proxies: dict[str, str] = Field(default_factory=dict)
    env_bot_proxies_raw: dict[str, str | None] = Field(
        default_factory=dict,
        exclude=True,
        repr=False,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        dynamic_source = _DynamicBotProxySource(settings_cls, env_settings, dotenv_settings)
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            dynamic_source,
            file_secret_settings,
        )

    @field_validator("telegram_proxy_mode", mode="before")
    @classmethod
    def _normalize_mode(cls, value: object) -> ProxyMode:
        if isinstance(value, ProxyMode):
            return value
        if value is None:
            return ProxyMode.GLOBAL
        cleaned = str(value).strip().lower()
        if not cleaned:
            return ProxyMode.GLOBAL
        try:
            return ProxyMode(cleaned)
        except ValueError as exc:
            allowed = ", ".join(mode.value for mode in ProxyMode)
            raise ValueError(f"TELEGRAM_PROXY_MODE must be one of: {allowed}") from exc

    @field_validator("telegram_proxy", mode="before")
    @classmethod
    def _validate_global_proxy(cls, value: object) -> str | None:
        return validate_proxy_url(value, label="TELEGRAM_PROXY")

    @field_validator("per_bot_proxies", mode="before")
    @classmethod
    def _validate_per_bot_proxies(cls, value: object) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError("per_bot_proxies must be a mapping of bot_name -> proxy_url")
        validated: dict[str, str] = {}
        for bot_name, raw_url in value.items():
            normalized_name = normalize_bot_name(str(bot_name))
            if not normalized_name:
                raise ValueError("per_bot_proxies keys must be non-empty bot names")
            normalized_url = validate_proxy_url(raw_url, label=f"Proxy for {normalized_name!r}")
            if normalized_url is not None:
                validated[normalized_name] = normalized_url
        return validated

    def get_env_proxy(self, bot_name: str) -> str | None:
        """Look up and validate ``<BOT_NAME>_PROXY`` loaded from environment or ``.env``."""
        env_key = bot_proxy_env_var(bot_name)
        raw = self.env_bot_proxies_raw.get(env_key)
        return validate_proxy_url(raw, label=env_key)


class ProxyResolver:
    """Resolves the effective proxy URL for a given bot according to mode and priority."""

    def __init__(self, settings: ProxySettings | None = None) -> None:
        self._settings = settings or ProxySettings(_env_file=None)

    @property
    def settings(self) -> ProxySettings:
        """Return underlying ProxySettings."""
        return self._settings

    @property
    def mode(self) -> ProxyMode:
        """Return active ProxyMode."""
        return self._settings.telegram_proxy_mode

    def validate_bot(self, bot_name: str, *, bot_proxy: str | None = None) -> str | None:
        """Validate proxy inputs for ``bot_name`` and return effective proxy URL."""
        validate_proxy_url(bot_proxy, label=f"Proxy for bot {bot_name!r}")
        self._settings.get_env_proxy(bot_name)
        return self.resolve(bot_name, bot_proxy=bot_proxy)

    def resolve(self, bot_name: str, *, bot_proxy: str | None = None) -> str | None:
        """Resolve effective proxy URL for ``bot_name`` according to configured mode.

        Priority:
        - ``DIRECT``: always ``None``.
        - ``GLOBAL``: ``TELEGRAM_PROXY`` (or ``None``).
        - ``PER_BOT``: explicit ``bot_proxy`` -> ``per_bot_proxies[bot_name]``
          -> ``<BOT_NAME>_PROXY`` -> fallback ``TELEGRAM_PROXY`` -> ``None``.
        """
        mode = self._settings.telegram_proxy_mode
        if mode == ProxyMode.DIRECT:
            return None

        if mode == ProxyMode.GLOBAL:
            return self._settings.telegram_proxy

        explicit = validate_proxy_url(bot_proxy, label=f"Proxy for bot {bot_name!r}")
        if explicit is not None:
            return explicit

        mapped = self._settings.per_bot_proxies.get(normalize_bot_name(bot_name))
        if mapped is not None:
            return mapped

        env_specific = self._settings.get_env_proxy(bot_name)
        if env_specific is not None:
            return env_specific

        return self._settings.telegram_proxy


def build_proxy_resolver(
    proxy_resolver: ProxyResolver | None = None,
    telegram_proxy: str | None = None,
) -> ProxyResolver:
    """Build a ProxyResolver from an explicit resolver or legacy ``telegram_proxy`` string."""
    if proxy_resolver is not None:
        return proxy_resolver
    if telegram_proxy is not None:
        return ProxyResolver(
            ProxySettings(
                _env_file=None,
                telegram_proxy_mode=ProxyMode.GLOBAL,
                telegram_proxy=telegram_proxy,
            )
        )
    return ProxyResolver(ProxySettings(_env_file=None))
