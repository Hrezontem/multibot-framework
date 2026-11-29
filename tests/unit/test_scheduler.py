"""Unit tests for SchedulerManager background task isolation and cancellation."""

from __future__ import annotations

import asyncio

import pytest

from framework.contracts import BackgroundTaskSpec, BotContext
from framework.scheduler import SchedulerError, SchedulerManager


async def test_scheduler_runs_tasks_isolates_errors_and_cancels_cleanly() -> None:
    scheduler = SchedulerManager()
    healthy_ticks = 0
    flaky_attempts = 0
    cancelled_flag = False

    async def healthy_task(_ctx: BotContext | None) -> None:
        nonlocal healthy_ticks
        healthy_ticks += 1

    async def flaky_task(_ctx: BotContext | None) -> None:
        nonlocal flaky_attempts
        flaky_attempts += 1
        if flaky_attempts == 1:
            raise RuntimeError("transient task error")

    async def long_running(_ctx: BotContext | None) -> None:
        nonlocal cancelled_flag
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled_flag = True
            raise

    scheduler.register_task(
        BackgroundTaskSpec(name="heartbeat", coro_factory=healthy_task, interval_seconds=0.02),
        owner="core",
    )
    scheduler.register_task(
        BackgroundTaskSpec(
            name="flaky",
            coro_factory=flaky_task,
            interval_seconds=0.02,
            restart_on_error=True,
            restart_delay=0.02,
        ),
        owner="alpha",
    )
    scheduler.register_task(
        BackgroundTaskSpec(name="daemon", coro_factory=long_running),
        owner="alpha",
    )

    with pytest.raises(SchedulerError):
        scheduler.register_task(
            BackgroundTaskSpec(name="heartbeat", coro_factory=healthy_task),
            owner="core",
        )

    scheduler.start_all()
    await asyncio.sleep(0.12)

    assert healthy_ticks >= 2
    assert flaky_attempts >= 2
    assert "alpha:daemon" in scheduler.list_active_tasks(owner="alpha")

    await scheduler.stop_owner_tasks("alpha", timeout=2.0)
    assert cancelled_flag is True
    assert scheduler.list_active_tasks(owner="alpha") == []
    assert "core:heartbeat" in scheduler.list_active_tasks(owner="core")

    await scheduler.stop_all(timeout=2.0)
    assert scheduler.list_active_tasks() == []
