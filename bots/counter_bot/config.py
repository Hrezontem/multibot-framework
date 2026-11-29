"""Counter Bot configuration."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from framework import BotSettingsBase


class CounterBotSettings(BotSettingsBase):
    """Settings for Counter Bot (env prefix: ``BOT_COUNTER_``)."""

    model_config = SettingsConfigDict(
        env_prefix="BOT_COUNTER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    heartbeat_interval: float = Field(default=60.0, gt=0.0)
