"""Notes Bot configuration."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import SettingsConfigDict

from framework import BotSettingsBase


class NotesBotSettings(BotSettingsBase):
    """Settings for Notes Bot (env prefix: ``BOT_NOTES_``)."""

    model_config = SettingsConfigDict(
        env_prefix="BOT_NOTES_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    max_notes_per_user: int = Field(default=20, ge=1)
