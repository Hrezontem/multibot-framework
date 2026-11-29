"""Stress tests for repeated cycles, consecutive errors, and concurrent background tasks."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from aiogram import Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetMe

from framework.contracts import BackgroundTaskSpec, BotContext, BotState, RestartPolicy
from framework.manager import BotManager
from framework.scheduler import SchedulerManager

TOKEN_A = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_B = "2000002:AAHExampleTokenBeta12345678901"


def _fake_bot_factory(sessions: list[AsyncMock]):
    def _factory(_token: str, _props: DefaultBotProperties | None) -> MagicMock:
        bot = MagicMock()
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    return _factory


async def test_stress_repeated_start_stop_and_restart_cycles() -> None:
    baseline_tasks = {t for t in asyncio.all_tasks() if not t.done()}
    sessions: list[AsyncMock] = []
    start_counts = {"alpha": 0, "beta": 0}

    async def polling_runner(dp: Dispatcher, _bot: object, _timeout: int) -> None:
        name = dp.workflow_data["bot_context"].name
        start_counts[name] += 1
        await asyncio.Future()

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=polling_runner,
    )
    manager.register(name="alpha", token=TOKEN_A, router=Router())
    manager.register(name="beta", token=TOKEN_B, router=Router())

    # 8 full start_all / stop_all cycles
    for _ in range(8):
        await manager.start_all()
        await asyncio.sleep(0.02)
        assert manager.get_status("alpha").state == BotState.RUNNING
        assert manager.get_status("beta").state == BotState.RUNNING
        await manager.stop_all(timeout=2.0)
        assert manager.get_status("alpha").state == BotState.STOPPED
        assert manager.get_status("beta").state == BotState.STOPPED

    # 8 controlled restarts of alpha while beta keeps running continuously
    await manager.start_all()
    await asyncio.sleep(0.02)
    beta_starts_before = start_counts["beta"]
    for _ in range(8):
        await manager.restart_bot("alpha", timeout=2.0)
        await asyncio.sleep(0.02)
        assert manager.get_status("alpha").state == BotState.RUNNING
        assert manager.get_status("beta").state == BotState.RUNNING
    assert start_counts["beta"] == beta_starts_before

    await manager.stop_all(timeout=2.0)
    assert len(sessions) == (8 * 2) + 2 + 8
    assert all(s.close.await_count == 1 for s in sessions)
    assert ({t for t in asyncio.all_tasks() if not t.done()} - baseline_tasks) == set()


async def test_stress_consecutive_failures_with_concurrent_healthy_bot_and_tasks() -> None:
    baseline_tasks = {t for t in asyncio.all_tasks() if not t.done()}
    sessions: list[AsyncMock] = []
    alpha_attempts = 0
    alpha_recovered = asyncio.Event()
    task_ticks: dict[int, int] = {i: 0 for i in range(10)}

    async def polling_runner(dp: Dispatcher, _bot: object, _timeout: int) -> None:
        nonlocal alpha_attempts
        name = dp.workflow_data["bot_context"].name
        if name == "alpha":
            alpha_attempts += 1
            if alpha_attempts <= 5:
                raise TelegramNetworkError(method=GetMe(), message=f"burst fail #{alpha_attempts}")
            alpha_recovered.set()
        await asyncio.Future()

    scheduler = SchedulerManager()
    for idx in range(10):
        async def _worker(_ctx: BotContext | None, task_idx: int = idx) -> None:
            task_ticks[task_idx] += 1
            if task_idx % 3 == 0 and task_ticks[task_idx] == 1:
                raise RuntimeError(f"task {task_idx} first-run failure")

        scheduler.register_task(
            BackgroundTaskSpec(
                name=f"job_{idx}",
                coro_factory=_worker,
                interval_seconds=0.015,
                restart_on_error=True,
                restart_delay=0.01,
            ),
            owner="core" if idx % 2 == 0 else "beta",
        )

    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=polling_runner,
    )
    manager.register(
        name="alpha",
        token=TOKEN_A,
        router=Router(),
        restart_policy=RestartPolicy(
            initial_delay=0.01,
            max_delay=0.02,
            backoff_factor=1.5,
            jitter=0.0,
            max_retries=10,
        ),
    )
    manager.register(name="beta", token=TOKEN_B, router=Router())

    scheduler.start_owner_tasks("core")
    await manager.start_all()
    scheduler.start_owner_tasks("beta")

    await asyncio.wait_for(alpha_recovered.wait(), timeout=3.0)
    await asyncio.sleep(0.08)

    assert alpha_attempts == 6
    assert manager.get_status("alpha").state == BotState.RUNNING
    assert manager.get_status("alpha").restart_count == 5
    assert manager.get_status("beta").state == BotState.RUNNING
    assert all(ticks >= 2 for ticks in task_ticks.values())

    await manager.stop_all(timeout=2.0)
    await scheduler.stop_all(timeout=2.0)
    assert scheduler.list_active_tasks() == []
    assert len(sessions) == 7  # 6 for alpha + 1 for beta
    assert all(s.close.await_count == 1 for s in sessions)
    assert ({t for t in asyncio.all_tasks() if not t.done()} - baseline_tasks) == set()
