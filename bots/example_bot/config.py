"""Example Bot configuration based on framework BotSettingsBase."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from framework import BotSettingsBase


class ExampleBotSettings(BotSettingsBase):
    """Settings for the demonstration Example Bot (env prefix: ``BOT_EXAMPLE_``)."""

    model_config = SettingsConfigDict(
        env_prefix="BOT_EXAMPLE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    greeting: str = "Hello from MultiBot Framework!"
    heartbeat_interval: float = Field(default=30.0, gt=0.0)
