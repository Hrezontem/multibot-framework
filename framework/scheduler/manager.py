"""Isolated background task scheduler built on standard asyncio."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from framework.contracts.exceptions import FrameworkError
from framework.contracts.models import BackgroundTaskSpec, BotContext
from framework.logging.context import bot_log_context

logger = logging.getLogger("framework.scheduler")


class SchedulerError(FrameworkError):
    """Raised when registering or managing background tasks fails."""


@dataclass(slots=True)
class _ManagedTask:
    owner: str
    spec: BackgroundTaskSpec
    context: BotContext | None
    task: asyncio.Task[None] | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.owner, self.spec.name)

    @property
    def is_running(self) -> bool:
        return self.task is not None and not self.task.done()


class SchedulerManager:
    """Manages non-blocking, error-isolated background tasks for core and bots."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[str, str], _ManagedTask] = {}

    def register_task(
        self,
        spec: BackgroundTaskSpec,
        *,
        context: BotContext | None = None,
        owner: str = "core",
    ) -> None:
        """Register a background task under ``owner`` (``'core'`` or bot name)."""
        key = (owner, spec.name)
        if key in self._tasks:
            raise SchedulerError(
                f"Background task {spec.name!r} is already registered for owner {owner!r}"
            )
        self._tasks[key] = _ManagedTask(owner=owner, spec=spec, context=context)

    def set_owner_context(self, owner: str, context: BotContext | None) -> None:
        """Update the BotContext passed to all tasks owned by ``owner``."""
        for managed in self._tasks.values():
            if managed.owner == owner:
                managed.context = context

    def start_owner_tasks(
        self,
        owner: str,
        *,
        context: BotContext | None = None,
    ) -> None:
        """Start all registered tasks for ``owner`` that are not currently running."""
        for managed in self._tasks.values():
            if managed.owner != owner:
                continue
            if context is not None:
                managed.context = context
            if managed.is_running:
                continue
            managed.task = asyncio.create_task(
                self._run_task(managed),
                name=f"bg:{owner}:{managed.spec.name}",
            )

    def start_all(self) -> None:
        """Start all registered background tasks across all owners."""
        owners = {managed.owner for managed in self._tasks.values()}
        for owner in owners:
            self.start_owner_tasks(owner)

    async def stop_owner_tasks(self, owner: str, timeout: float = 10.0) -> None:
        """Cancel and await all running tasks for ``owner`` within ``timeout``."""
        running = [
            managed.task
            for managed in self._tasks.values()
            if managed.owner == owner and managed.task is not None and not managed.task.done()
        ]
        await self._cancel_tasks(running, label=f"owner={owner}", timeout=timeout)
        for managed in self._tasks.values():
            if managed.owner == owner and managed.task is not None and managed.task.done():
                managed.task = None

    async def stop_all(self, timeout: float = 15.0) -> None:
        """Cancel and await all running background tasks within ``timeout``."""
        running = [
            managed.task
            for managed in self._tasks.values()
            if managed.task is not None and not managed.task.done()
        ]
        await self._cancel_tasks(running, label="all", timeout=timeout)
        for managed in self._tasks.values():
            if managed.task is not None and managed.task.done():
                managed.task = None

    def list_active_tasks(self, owner: str | None = None) -> list[str]:
        """Return names of currently running tasks, optionally filtered by ``owner``."""
        return [
            f"{managed.owner}:{managed.spec.name}"
            for managed in self._tasks.values()
            if managed.is_running and (owner is None or managed.owner == owner)
        ]

    async def _run_task(self, managed: _ManagedTask) -> None:
        spec = managed.spec
        comp = f"scheduler:{spec.name}"
        with bot_log_context(managed.owner, comp):
            logger.info("Background task started")
            try:
                while True:
                    try:
                        await spec.coro_factory(managed.context)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("Background task raised an unhandled exception")
                        if not spec.restart_on_error:
                            break
                        await asyncio.sleep(spec.restart_delay)
                        continue

                    if spec.interval_seconds is None:
                        break
                    await asyncio.sleep(spec.interval_seconds)
            except asyncio.CancelledError:
                logger.info("Background task cancelled")
                raise
            finally:
                logger.debug("Background task stopped")

    async def _cancel_tasks(
        self,
        tasks: list[asyncio.Task[None]],
        *,
        label: str,
        timeout: float,
    ) -> None:
        if not tasks:
            return
        for task in tasks:
            task.cancel()
        done, pending = await asyncio.wait(tasks, timeout=timeout)
        for task in done:
            try:
                task.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Background task errored during shutdown (%s)", label)
        if pending:
            names = [t.get_name() for t in pending]
            logger.warning(
                "Timed out waiting %.1fs for background tasks (%s): %s",
                timeout,
                label,
                names,
            )
