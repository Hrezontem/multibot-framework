"""Integration tests for lifecycle, backoff/jitter, fatal failure, and zero resource leaks."""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import aiohttp
from aiogram import Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramNetworkError, TelegramServerError, TelegramUnauthorizedError
from aiogram.methods import GetMe

from framework.config import AppSettings, DatabaseSettings, LoggingSettings, SettingsBundle
from framework.contracts import BackgroundTaskSpec, BotContext, BotState, RestartPolicy
from framework.lifecycle import MultiBotApplication
from framework.manager import BotManager
from framework.scheduler import SchedulerManager

TOKEN_A = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_B = "2000002:AAHExampleTokenBeta12345678901"


def _settings() -> SettingsBundle:
    return SettingsBundle(
        app=AppSettings(
            _env_file=None,
            app_name="fault-test",
            app_env="test",
            shutdown_timeout=2.0,
            db_wait_timeout=1.0,
            db_wait_interval=0.1,
        ),
        database=DatabaseSettings(_env_file=None, postgres_password="secret"),
        logging=LoggingSettings(_env_file=None, log_level="WARNING", log_format="console"),
    )


def _fake_bot_factory(sessions: list[AsyncMock]):
    def _factory(_token: str, _props: DefaultBotProperties | None) -> MagicMock:
        bot = MagicMock()
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    return _factory


async def test_exponential_backoff_jitter_and_max_retries_exhaustion() -> None:
    sessions: list[AsyncMock] = []
    attempt_times: list[float] = []

    async def failing_polling(dp: Dispatcher, _bot: object, _timeout: int) -> None:
        name = dp.workflow_data["bot_context"].name
        if name == "flaky":
            attempt_times.append(time.monotonic())
            idx = len(attempt_times)
            if idx == 1:
                raise TelegramNetworkError(method=GetMe(), message="net down")
            if idx == 2:
                raise TelegramServerError(method=GetMe(), message="502 bad gateway")
            raise aiohttp.ClientError("socket reset")
        await asyncio.Future()

    manager = BotManager(
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=failing_polling,
    )
    manager.register(
        name="flaky",
        token=TOKEN_A,
        router=Router(),
        restart_policy=RestartPolicy(
            enabled=True,
            initial_delay=0.05,
            max_delay=0.2,
            backoff_factor=2.0,
            jitter=0.25,
            max_retries=2,
        ),
    )
    manager.register(name="steady", token=TOKEN_B, router=Router())

    await manager.start_all()
    try:
        for _ in range(40):
            if manager.get_status("flaky").state == BotState.FAILED:
                break
            await asyncio.sleep(0.025)

        flaky_status = manager.get_status("flaky")
        assert flaky_status.state == BotState.FAILED
        assert flaky_status.restart_count == 2
        assert len(attempt_times) == 3

        # Verify exponential growth with bounded jitter: gap1 ~0.05 (0.0375..0.0625), gap2 ~0.10 (0.075..0.125)
        gap1 = attempt_times[1] - attempt_times[0]
        gap2 = attempt_times[2] - attempt_times[1]
        assert 0.03 <= gap1 <= 0.12
        assert 0.06 <= gap2 <= 0.25

        assert manager.get_status("steady").state == BotState.RUNNING
    finally:
        await manager.stop_all(timeout=2.0)
    assert len(sessions) == 4  # 3 for flaky + 1 for steady
    assert all(s.close.await_count == 1 for s in sessions)


async def test_graceful_shutdown_leaves_zero_leaked_tasks_or_sessions() -> None:
    baseline_tasks = {t for t in asyncio.all_tasks() if not t.done()}
    sessions: list[AsyncMock] = []
    bg_cancelled = asyncio.Event()

    async def mock_polling(dp: Dispatcher, _bot: object, _timeout: int) -> None:
        name = dp.workflow_data["bot_context"].name
        if name == "unauth":
            raise TelegramUnauthorizedError(method=GetMe(), message="401 Unauthorized")
        await asyncio.Future()

    async def bg_loop(_ctx: BotContext | None) -> None:
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            bg_cancelled.set()
            raise

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=mock_polling,
    )

    def _register(mgr: BotManager) -> None:
        mgr.register(name="unauth", token=TOKEN_A, router=Router())
        mgr.register(
            name="healthy",
            token=TOKEN_B,
            router=Router(),
            background_tasks=[BackgroundTaskSpec(name="worker", coro_factory=bg_loop)],
        )
        scheduler.register_task(
            BackgroundTaskSpec(name="core_tick", coro_factory=bg_loop),
            owner="core",
        )

    app = MultiBotApplication(
        settings=_settings(),
        register_bots=_register,
        enable_database=False,
        scheduler=scheduler,
        bot_manager=manager,
    )

    run_task = asyncio.create_task(app.run())
    await asyncio.sleep(0.08)

    assert manager.get_status("unauth").state == BotState.FAILED
    assert manager.get_status("healthy").state == BotState.RUNNING
    assert "healthy:worker" in scheduler.list_active_tasks()
    assert "core:core_tick" in scheduler.list_active_tasks()

    app.request_stop()
    await asyncio.wait_for(run_task, timeout=3.0)
    await asyncio.sleep(0.02)

    assert bg_cancelled.is_set()
    assert scheduler.list_active_tasks() == []
    assert len(sessions) == 2
    assert all(s.close.await_count == 1 for s in sessions)

    remaining_tasks = {t for t in asyncio.all_tasks() if not t.done()} - baseline_tasks
    assert remaining_tasks == set(), f"Leaked tasks detected: {remaining_tasks}"
