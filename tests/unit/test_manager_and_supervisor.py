"""Unit tests for BotManager, BotSupervisor isolation, backoff, and controlled restart."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe

from framework.contracts import BackgroundTaskSpec, BotContext, BotState, BotStateError, RestartPolicy
from framework.manager import BotManager
from framework.scheduler import SchedulerManager

TOKEN_A = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_B = "2000002:AAHExampleTokenBeta12345678901"


def _make_fake_bot(created_sessions: list[AsyncMock]):
    def _factory(token: str, default_properties: DefaultBotProperties | None):
        _ = (token, default_properties)
        bot = MagicMock()
        session = AsyncMock()
        session.close = AsyncMock()
        bot.session = session
        created_sessions.append(session)
        return bot

    return _factory


async def test_two_independent_bots_start_and_stop_gracefully() -> None:
    sessions: list[AsyncMock] = []
    started_bots: list[str] = []
    stop_events: dict[str, asyncio.Event] = {}

    async def mock_polling(dp: Dispatcher, bot: object, timeout: int) -> None:
        _ = (bot, timeout)
        ctx = dp.workflow_data["bot_context"]
        started_bots.append(ctx.name)
        ev = asyncio.Event()
        stop_events[ctx.name] = ev
        try:
            await ev.wait()
        except asyncio.CancelledError:
            raise

    manager = BotManager(
        bot_factory=_make_fake_bot(sessions),
        polling_runner=mock_polling,
    )
    manager.register(
        name="alpha",
        token=TOKEN_A,
        router=Router(),
        dependencies={"service_tag": "alpha-svc"},
    )
    manager.register(
        name="beta",
        token=TOKEN_B,
        router=Router(),
        dependencies=lambda ctx: {"bot_label": f"label:{ctx.name}"},
    )

    await manager.start_all()
    await asyncio.sleep(0.05)

    assert set(started_bots) == {"alpha", "beta"}
    statuses = manager.list_statuses()
    assert statuses["alpha"].state == BotState.RUNNING
    assert statuses["beta"].state == BotState.RUNNING

    # Verify independent Dispatchers & workflow_data DI
    dp_a = manager._supervisors["alpha"]._dp
    dp_b = manager._supervisors["beta"]._dp
    assert dp_a is not None and dp_b is not None and dp_a is not dp_b
    assert dp_a.workflow_data["service_tag"] == "alpha-svc"
    assert "bot_label" not in dp_a.workflow_data
    assert dp_b.workflow_data["bot_label"] == "label:beta"

    await manager.stop_all(timeout=2.0)
    assert manager.get_status("alpha").state == BotState.STOPPED
    assert manager.get_status("beta").state == BotState.STOPPED
    assert len(sessions) == 2
    assert all(session.close.await_count == 1 for session in sessions)


async def test_fatal_error_in_one_bot_does_not_stop_other_bot() -> None:
    sessions: list[AsyncMock] = []
    beta_alive = asyncio.Event()

    async def mock_polling(dp: Dispatcher, bot: object, timeout: int) -> None:
        _ = (bot, timeout)
        name = dp.workflow_data["bot_context"].name
        if name == "alpha":
            raise TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")
        beta_alive.set()
        await asyncio.Future()

    manager = BotManager(
        bot_factory=_make_fake_bot(sessions),
        polling_runner=mock_polling,
    )
    manager.register(name="alpha", token=TOKEN_A, router=Router())
    manager.register(name="beta", token=TOKEN_B, router=Router())

    await manager.start_all()
    await asyncio.wait_for(beta_alive.wait(), timeout=2.0)
    await asyncio.sleep(0.05)

    assert manager.get_status("alpha").state == BotState.FAILED
    assert "TelegramUnauthorizedError" in (manager.get_status("alpha").last_error or "")
    assert manager.get_status("beta").state == BotState.RUNNING

    await manager.stop_all(timeout=2.0)
    assert all(session.close.await_count == 1 for session in sessions)


async def test_transient_error_triggers_backoff_and_recovery() -> None:
    sessions: list[AsyncMock] = []
    attempts = {"alpha": 0}
    recovered = asyncio.Event()

    async def mock_polling(dp: Dispatcher, bot: object, timeout: int) -> None:
        _ = (bot, timeout)
        name = dp.workflow_data["bot_context"].name
        if name == "alpha":
            attempts["alpha"] += 1
            if attempts["alpha"] == 1:
                raise TelegramNetworkError(method=GetMe(), message="Temporary timeout")
            recovered.set()
        await asyncio.Future()

    manager = BotManager(
        bot_factory=_make_fake_bot(sessions),
        polling_runner=mock_polling,
    )
    manager.register(
        name="alpha",
        token=TOKEN_A,
        router=Router(),
        restart_policy=RestartPolicy(initial_delay=0.05, max_delay=0.1, jitter=0.0),
    )

    await manager.start_all()
    await asyncio.wait_for(recovered.wait(), timeout=2.0)
    await asyncio.sleep(0.02)

    status = manager.get_status("alpha")
    assert status.state == BotState.RUNNING
    assert status.restart_count == 1
    assert attempts["alpha"] == 2

    await manager.stop_all(timeout=2.0)
    assert len(sessions) == 2
    assert all(session.close.await_count == 1 for session in sessions)


async def test_controlled_restart_affects_only_target_bot() -> None:
    sessions: list[AsyncMock] = []
    starts = {"alpha": 0, "beta": 0}
    beta_cancelled = False

    async def mock_polling(dp: Dispatcher, bot: object, timeout: int) -> None:
        nonlocal beta_cancelled
        _ = (bot, timeout)
        name = dp.workflow_data["bot_context"].name
        starts[name] += 1
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            if name == "beta":
                beta_cancelled = True
            raise

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_make_fake_bot(sessions),
        polling_runner=mock_polling,
    )
    manager.register(name="alpha", token=TOKEN_A, router=Router())
    manager.register(name="beta", token=TOKEN_B, router=Router())
    manager.register(name="gamma", token=None, router=Router(), enabled=False)

    await manager.start_all()
    await asyncio.sleep(0.05)

    await manager.restart_bot("alpha", timeout=2.0)
    await asyncio.sleep(0.05)

    assert starts == {"alpha": 2, "beta": 1}
    assert beta_cancelled is False
    assert manager.get_status("alpha").state == BotState.RUNNING
    assert manager.get_status("alpha").restart_count >= 1
    assert manager.get_status("beta").state == BotState.RUNNING
    assert manager.get_status("gamma").state == BotState.DISABLED

    with pytest.raises(BotStateError):
        await manager.start_bot("gamma")

    await manager.stop_all(timeout=2.0)
    assert len(sessions) == 3
    assert all(session.close.await_count == 1 for session in sessions)


async def test_bot_scoped_background_tasks_and_lifecycle_hooks() -> None:
    sessions: list[AsyncMock] = []
    events: list[str] = []
    task_stopped = asyncio.Event()

    async def mock_polling(dp: Dispatcher, bot: object, timeout: int) -> None:
        _ = (dp, bot, timeout)
        await asyncio.Future()

    async def on_startup(ctx: BotContext) -> None:
        events.append(f"startup:{ctx.name}")

    async def on_shutdown(ctx: BotContext) -> None:
        events.append(f"shutdown:{ctx.name}")
        raise RuntimeError("shutdown hook error must not leak session")

    async def bot_bg_worker(ctx: BotContext | None) -> None:
        assert ctx is not None and ctx.name == "alpha"
        events.append(f"bg:{ctx.name}")
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            task_stopped.set()
            raise

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_make_fake_bot(sessions),
        polling_runner=mock_polling,
    )
    manager.register(
        name="alpha",
        token=TOKEN_A,
        router=Router(),
        on_startup=on_startup,
        on_shutdown=on_shutdown,
        background_tasks=[BackgroundTaskSpec(name="sync", coro_factory=bot_bg_worker)],
    )

    await manager.start_all()
    await asyncio.sleep(0.05)

    assert "startup:alpha" in events
    assert "bg:alpha" in events
    assert "alpha:sync" in scheduler.list_active_tasks(owner="alpha")

    await manager.stop_all(timeout=2.0)
    await asyncio.wait_for(task_stopped.wait(), timeout=2.0)
    assert "shutdown:alpha" in events
    assert scheduler.list_active_tasks() == []
    assert len(sessions) == 1
    assert sessions[0].close.await_count == 1
