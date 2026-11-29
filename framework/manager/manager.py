"""BotManager orchestrating bot registration, startup, isolation, and shutdown."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from aiogram import BaseMiddleware, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.base import BaseStorage
from pydantic import BaseModel, SecretStr

from framework.contracts.exceptions import InvalidBotConfigError
from framework.contracts.models import (
    BackgroundTaskSpec,
    BotDefinition,
    BotStatus,
    DependencySpec,
    ErrorHandlerSpec,
    LifecycleHook,
    RestartPolicy,
)
from framework.database.manager import DatabaseManager
from framework.manager.registry import BotRegistry
from framework.manager.supervisor import BotFactory, BotSupervisor, PollingRunner
from framework.network.proxy import (
    ProxyResolver,
    build_proxy_resolver,
    extract_bot_proxy,
    sanitize_proxy_credentials,
)
from framework.scheduler.manager import SchedulerManager

logger = logging.getLogger("framework.manager")


class BotManager:
    """Central registry and lifecycle coordinator for multiple independent Telegram bots."""

    def __init__(
        self,
        *,
        db: DatabaseManager | None = None,
        scheduler: SchedulerManager | None = None,
        proxy_resolver: ProxyResolver | None = None,
        telegram_proxy: str | None = None,
        bot_factory: BotFactory | None = None,
        polling_runner: PollingRunner | None = None,
    ) -> None:
        self._db = db
        self._scheduler = scheduler
        self._proxy_resolver = build_proxy_resolver(proxy_resolver, telegram_proxy)
        self._bot_factory = bot_factory
        self._polling_runner = polling_runner
        self._registry = BotRegistry()
        self._supervisors: dict[str, BotSupervisor] = {}

    def register(
        self,
        *,
        name: str,
        token: SecretStr | str | None,
        router: Router,
        enabled: bool = True,
        config: BaseModel | None = None,
        dependencies: DependencySpec | None = None,
        middlewares: Sequence[BaseMiddleware] = (),
        error_handlers: Sequence[ErrorHandlerSpec] = (),
        storage: BaseStorage | None = None,
        default_properties: DefaultBotProperties | None = None,
        restart_policy: RestartPolicy | None = None,
        background_tasks: Sequence[BackgroundTaskSpec] = (),
        inject_db_session: bool = True,
        polling_timeout: int = 30,
        proxy: str | None = None,
        on_startup: LifecycleHook | None = None,
        on_shutdown: LifecycleHook | None = None,
    ) -> None:
        """Register a bot using keyword arguments."""
        definition = BotDefinition(
            name=name,
            token=token,
            router=router,
            enabled=enabled,
            config=config,
            dependencies=dependencies,
            middlewares=tuple(middlewares),
            error_handlers=tuple(error_handlers),
            storage=storage,
            default_properties=default_properties,
            restart_policy=restart_policy or RestartPolicy(),
            background_tasks=tuple(background_tasks),
            inject_db_session=inject_db_session,
            polling_timeout=polling_timeout,
            proxy=proxy,
            on_startup=on_startup,
            on_shutdown=on_shutdown,
        )
        self.register_definition(definition)

    def register_definition(self, definition: BotDefinition) -> None:
        """Register a pre-built ``BotDefinition``."""
        try:
            self._proxy_resolver.validate_bot(
                definition.name,
                bot_proxy=extract_bot_proxy(definition.proxy, definition.config),
            )
        except ValueError as exc:
            raise InvalidBotConfigError(sanitize_proxy_credentials(str(exc))) from exc

        self._registry.register(definition)
        if definition.background_tasks:
            if self._scheduler is not None:
                for task_spec in definition.background_tasks:
                    self._scheduler.register_task(task_spec, owner=definition.name)
            else:
                logger.warning(
                    "Bot %r defines background_tasks, but no SchedulerManager is attached",
                    definition.name,
                )

        self._supervisors[definition.name] = BotSupervisor(
            definition,
            db=self._db,
            scheduler=self._scheduler,
            proxy_resolver=self._proxy_resolver,
            bot_factory=self._bot_factory,
            polling_runner=self._polling_runner,
        )

    async def start_all(self) -> None:
        """Start all enabled registered bots concurrently."""
        for definition in self._registry:
            if definition.enabled:
                await self._supervisors[definition.name].start()

    async def stop_all(self, timeout: float = 15.0) -> None:
        """Gracefully stop all running bots concurrently."""
        if not self._supervisors:
            return
        await asyncio.gather(
            *(supervisor.stop(timeout=timeout) for supervisor in self._supervisors.values())
        )

    async def start_bot(self, name: str) -> None:
        """Start a specific registered bot by name."""
        supervisor = self._get_supervisor(name)
        await supervisor.start()

    async def stop_bot(self, name: str, timeout: float = 10.0) -> None:
        """Stop a specific registered bot by name."""
        supervisor = self._get_supervisor(name)
        await supervisor.stop(timeout=timeout)

    async def restart_bot(self, name: str, timeout: float = 10.0) -> None:
        """Restart a specific registered bot without affecting other bots."""
        supervisor = self._get_supervisor(name)
        await supervisor.restart(timeout=timeout)

    def get_status(self, name: str) -> BotStatus:
        """Return runtime status for a specific bot."""
        return self._get_supervisor(name).status()

    def list_statuses(self) -> dict[str, BotStatus]:
        """Return runtime statuses for all registered bots."""
        return {name: supervisor.status() for name, supervisor in self._supervisors.items()}

    def _get_supervisor(self, name: str) -> BotSupervisor:
        self._registry.get(name)
        return self._supervisors[name]
