"""Unit tests for configuration validation and centralized logging."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from framework.config import BotSettingsBase, DatabaseSettings, LoggingSettings
from framework.logging import bot_log_context, setup_logging


class _SampleBotSettings(BotSettingsBase):
    model_config = SettingsConfigDict(env_prefix="TEST_BOT_SAMPLE_", env_file=None)


def test_database_settings_escapes_password_in_dsn() -> None:
    db_settings = DatabaseSettings(
        _env_file=None,
        postgres_user="user@name",
        postgres_password="p@ss:word/1",
        postgres_host="127.0.0.1",
        postgres_port=5432,
        postgres_db="multibot",
    )
    dsn = db_settings.async_dsn
    assert "user%40name:p%40ss%3Aword%2F1@127.0.0.1:5432/multibot" in dsn
    assert dsn.startswith("postgresql+asyncpg://")


def test_bot_settings_requires_token_when_enabled() -> None:
    with pytest.raises(ValidationError):
        _SampleBotSettings(enabled=True, token=None)

    disabled = _SampleBotSettings(enabled=False, token=None)
    assert disabled.enabled is False


def test_logging_json_format_and_bot_filter(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging(LoggingSettings(_env_file=None, log_level="INFO", log_format="json", log_bot_filter="alpha"))
    logger = logging.getLogger("tests.logging")

    with bot_log_context("beta", "poller"):
        logger.info("ignored event")

    with bot_log_context("alpha", "handler"):
        try:
            raise ValueError("boom")
        except ValueError:
            logger.exception("alpha failed")

    captured = capsys.readouterr().out.strip().splitlines()
    assert len(captured) == 1
    payload = json.loads(captured[0])
    assert payload["bot"] == "alpha"
    assert payload["component"] == "handler"
    assert payload["level"] == "ERROR"
    assert payload["message"] == "alpha failed"
    assert "ValueError: boom" in payload["exception"]


async def test_logging_context_isolated_across_concurrent_tasks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    setup_logging(LoggingSettings(_env_file=None, log_level="INFO", log_format="json"))
    logger = logging.getLogger("tests.concurrent")

    async def worker(bot_name: str) -> None:
        with bot_log_context(bot_name, "worker"):
            await asyncio.sleep(0.01)
            logger.info("tick")

    await asyncio.gather(worker("bot_one"), worker("bot_two"))

    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert {entry["bot"] for entry in lines} == {"bot_one", "bot_two"}
    assert all(entry["component"] == "worker" for entry in lines)
