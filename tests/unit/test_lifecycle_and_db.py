"""Unit tests for MultiBotApplication lifecycle, DatabaseManager, and DbSessionMiddleware."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from framework.config import AppSettings, DatabaseSettings, LoggingSettings, SettingsBundle
from framework.database import DatabaseManager, DbSessionMiddleware, bot_table_name
from framework.lifecycle import MultiBotApplication
from framework.scheduler import SchedulerManager


def _make_settings() -> SettingsBundle:
    return SettingsBundle(
        app=AppSettings(
            _env_file=None,
            app_name="test-app",
            app_env="test",
            shutdown_timeout=2.0,
            db_wait_timeout=1.0,
            db_wait_interval=0.1,
        ),
        database=DatabaseSettings(_env_file=None, postgres_password="secret"),
        logging=LoggingSettings(_env_file=None, log_level="INFO", log_format="console"),
    )


def test_bot_table_name_helper() -> None:
    assert bot_table_name("example-bot", "users") == "example_bot_users"
    with pytest.raises(ValueError):
        bot_table_name("123bad", "users")
    with pytest.raises(ValueError):
        bot_table_name("good", "BadTable")


async def test_database_manager_transaction_commit_and_rollback() -> None:
    fake_session = AsyncMock()
    fake_session_ctx = MagicMock()
    fake_session_ctx.__aenter__ = AsyncMock(return_value=fake_session)
    fake_session_ctx.__aexit__ = AsyncMock(return_value=False)

    fake_engine = MagicMock()
    fake_engine.dispose = AsyncMock()

    db = DatabaseManager(
        DatabaseSettings(_env_file=None, postgres_password="secret"),
        engine=fake_engine,
    )
    db._session_factory = MagicMock(return_value=fake_session_ctx)

    async with db.transaction() as sess:
        assert sess is fake_session
    fake_session.commit.assert_awaited_once()
    fake_session.rollback.assert_not_awaited()

    fake_session.commit.reset_mock()
    fake_session.rollback.reset_mock()

    with pytest.raises(RuntimeError):
        async with db.transaction():
            raise RuntimeError("tx error")
    fake_session.rollback.assert_awaited_once()
    fake_session.commit.assert_not_awaited()

    await db.dispose()
    fake_engine.dispose.assert_awaited_once()


async def test_db_session_middleware_injects_db_and_session() -> None:
    fake_session = object()
    fake_db = MagicMock(spec=DatabaseManager)

    @asynccontextmanager
    async def _tx():
        yield fake_session

    fake_db.transaction = _tx
    middleware = DbSessionMiddleware(fake_db)

    seen_data: dict[str, object] = {}

    async def handler(_event: object, data: dict[str, object]) -> str:
        seen_data.update(data)
        return "ok"

    result = await middleware(handler, object(), {})
    assert result == "ok"
    assert seen_data["db"] is fake_db
    assert seen_data["session"] is fake_session


async def test_application_run_and_graceful_shutdown() -> None:
    fake_db = MagicMock(spec=DatabaseManager)
    fake_db.wait_for_db = AsyncMock()
    fake_db.dispose = AsyncMock()

    fake_bot_manager = MagicMock()
    fake_bot_manager.start_all = AsyncMock()
    fake_bot_manager.stop_all = AsyncMock()

    scheduler = SchedulerManager()
    registered_called = False

    def _register(manager: object) -> None:
        nonlocal registered_called
        assert manager is fake_bot_manager
        registered_called = True

    app = MultiBotApplication(
        settings=_make_settings(),
        register_bots=_register,
        enable_database=True,
        enable_scheduler=True,
        db_manager=fake_db,
        scheduler=scheduler,
        bot_manager=fake_bot_manager,
    )

    run_task = asyncio.create_task(app.run())
    await asyncio.sleep(0.05)
    assert registered_called is True
    fake_db.wait_for_db.assert_awaited_once()
    fake_bot_manager.start_all.assert_awaited_once()

    app.request_stop()
    await asyncio.wait_for(run_task, timeout=2.0)

    fake_bot_manager.stop_all.assert_awaited_once()
    fake_db.dispose.assert_awaited_once()


async def test_application_end_to_end_with_real_manager_and_scheduler() -> None:
    from aiogram import Router
    from aiogram.client.default import DefaultBotProperties
    from framework import BotManager, BotState

    sessions: list[AsyncMock] = []

    def bot_factory(_token: str, _props: DefaultBotProperties | None) -> MagicMock:
        bot = MagicMock()
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    async def polling_runner(_dp: object, _bot: object, _timeout: int) -> None:
        await asyncio.Future()

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=bot_factory,
        polling_runner=polling_runner,
    )

    def _register(mgr: BotManager) -> None:
        mgr.register(name="bot_one", token="1000001:AAHExampleTokenAlpha1234567890", router=Router())
        mgr.register(name="bot_two", token="2000002:AAHExampleTokenBeta12345678901", router=Router())

    app = MultiBotApplication(
        settings=_make_settings(),
        register_bots=_register,
        enable_database=False,
        scheduler=scheduler,
        bot_manager=manager,
    )

    run_task = asyncio.create_task(app.run())
    await asyncio.sleep(0.05)

    assert manager.get_status("bot_one").state == BotState.RUNNING
    assert manager.get_status("bot_two").state == BotState.RUNNING

    app.request_stop()
    await asyncio.wait_for(run_task, timeout=2.0)

    assert manager.get_status("bot_one").state == BotState.STOPPED
    assert manager.get_status("bot_two").state == BotState.STOPPED
    assert len(sessions) == 2
    assert all(s.close.await_count == 1 for s in sessions)
