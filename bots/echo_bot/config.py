"""Echo Bot configuration."""

from __future__ import annotations

from pydantic_settings import SettingsConfigDict

from framework import BotSettingsBase


class EchoBotSettings(BotSettingsBase):
    """Settings for Echo Bot (env prefix: ``BOT_ECHO_``)."""

    model_config = SettingsConfigDict(
        env_prefix="BOT_ECHO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    prefix: str = "Echo:"
