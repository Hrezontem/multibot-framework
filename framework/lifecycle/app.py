"""Application lifecycle orchestration, signal handling, and graceful shutdown."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Callable
from typing import Any

from framework.config.settings import SettingsBundle, load_settings
from framework.contracts.models import BotRegistrar
from framework.database.manager import DatabaseManager
from framework.logging.context import bot_log_context
from framework.logging.setup import setup_logging
from framework.manager.manager import BotManager
from framework.network.proxy import ProxyResolver
from framework.scheduler.manager import SchedulerManager

logger = logging.getLogger("framework.lifecycle")

BotRegistrarInput = BotRegistrar | Callable[[BotManager], None]


class MultiBotApplication:
    """Coordinates infrastructure initialization, bot startup, and graceful shutdown."""

    def __init__(
        self,
        *,
        settings: SettingsBundle | None = None,
        register_bots: BotRegistrarInput | None = None,
        enable_database: bool = True,
        enable_scheduler: bool = True,
        db_manager: DatabaseManager | None = None,
        scheduler: SchedulerManager | None = None,
        bot_manager: BotManager | None = None,
    ) -> None:
        self._settings = settings or load_settings()
        self._register_bots = register_bots
        self._enable_database = enable_database
        self._enable_scheduler = enable_scheduler

        self._db = db_manager
        self._scheduler = scheduler
        self._bot_manager = bot_manager

        self._stop_event = asyncio.Event()
        self._started = False
        self._shutting_down = False

    @property
    def settings(self) -> SettingsBundle:
        return self._settings

    @property
    def db(self) -> DatabaseManager | None:
        return self._db

    @property
    def scheduler(self) -> SchedulerManager | None:
        return self._scheduler

    @property
    def bot_manager(self) -> BotManager:
        if self._bot_manager is None:
            raise RuntimeError("MultiBotApplication has not been initialized yet")
        return self._bot_manager

    def request_stop(self) -> None:
        """Signal the running application loop to initiate graceful shutdown."""
        self._stop_event.set()

    async def startup(self) -> None:
        """Initialize logging, DB pool, scheduler, and start registered bots."""
        if self._started:
            return

        setup_logging(self._settings.logging)
        self._stop_event.clear()
        self._shutting_down = False

        with bot_log_context("core", "lifecycle"):
            logger.info(
                "Starting application %s (env=%s)",
                self._settings.app.app_name,
                self._settings.app.app_env,
            )

            if self._enable_database:
                if self._db is None:
                    self._db = DatabaseManager(self._settings.database)
                await self._db.wait_for_db(
                    timeout=self._settings.app.db_wait_timeout,
                    interval=self._settings.app.db_wait_interval,
                )

            if self._enable_scheduler and self._scheduler is None:
                self._scheduler = SchedulerManager()

            if self._bot_manager is None:
                self._bot_manager = BotManager(
                    db=self._db,
                    scheduler=self._scheduler,
                    proxy_resolver=ProxyResolver(self._settings.proxy),
                )

            if self._register_bots is not None:
                if isinstance(self._register_bots, BotRegistrar):
                    self._register_bots.register_all(self._bot_manager)
                else:
                    self._register_bots(self._bot_manager)

            if self._scheduler is not None:
                self._scheduler.start_owner_tasks("core")

            await self._bot_manager.start_all()
            self._started = True
            logger.info("Application startup complete")

    async def shutdown(self) -> None:
        """Gracefully stop bots, background tasks, and dispose database connections."""
        if self._shutting_down:
            return
        self._shutting_down = True
        timeout = self._settings.app.shutdown_timeout

        with bot_log_context("core", "lifecycle"):
            logger.info("Shutting down application (timeout=%.1fs)", timeout)
            try:
                if self._bot_manager is not None:
                    await self._bot_manager.stop_all(timeout=timeout)
            finally:
                try:
                    if self._scheduler is not None:
                        await self._scheduler.stop_all(timeout=timeout)
                finally:
                    if self._db is not None:
                        await self._db.dispose()
                    self._started = False
                    logger.info("Application shutdown complete")

    async def run(self) -> None:
        """Run the application until stop is requested or OS termination signal arrives."""
        loop = asyncio.get_running_loop()
        restore_signals = self._install_signal_handlers(loop)
        try:
            await self.startup()
            await self._stop_event.wait()
        except asyncio.CancelledError:
            logger.info("Application task cancelled")
        finally:
            try:
                await self.shutdown()
            finally:
                restore_signals()

    def _install_signal_handlers(self, loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
        signals = [signal.SIGINT]
        if hasattr(signal, "SIGTERM"):
            signals.append(signal.SIGTERM)

        added_loop_signals: list[signal.Signals] = []
        previous_handlers: dict[signal.Signals, Any] = {}

        def _on_signal(sig_num: int) -> None:
            logger.info("Received termination signal %s", sig_num)
            self.request_stop()

        for sig in signals:
            try:
                loop.add_signal_handler(sig, _on_signal, sig.value)
                added_loop_signals.append(sig)
            except (NotImplementedError, RuntimeError):
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(
                    sig,
                    lambda s, _frame: loop.call_soon_threadsafe(_on_signal, s),
                )

        def _restore() -> None:
            for sig in added_loop_signals:
                loop.remove_signal_handler(sig)
            for sig, prev in previous_handlers.items():
                signal.signal(sig, prev)

        return _restore
