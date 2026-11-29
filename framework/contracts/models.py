"""Public contracts, dataclasses, protocols, and lifecycle state models."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from aiogram import BaseMiddleware, Bot, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.base import BaseStorage
from pydantic import BaseModel, SecretStr

if TYPE_CHECKING:
    from framework.database.manager import DatabaseManager
    from framework.scheduler.manager import SchedulerManager


class BotState(StrEnum):
    """Lifecycle states of a managed bot instance."""

    REGISTERED = "registered"
    DISABLED = "disabled"
    STARTING = "starting"
    RUNNING = "running"
    BACKOFF = "backoff"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RestartPolicy:
    """Retry and exponential backoff policy for transient bot polling errors."""

    enabled: bool = True
    initial_delay: float = 2.0
    max_delay: float = 60.0
    backoff_factor: float = 2.0
    jitter: float = 0.2
    max_retries: int | None = None

    def __post_init__(self) -> None:
        if self.initial_delay < 0:
            raise ValueError("initial_delay must be >= 0")
        if self.max_delay < self.initial_delay:
            raise ValueError("max_delay must be >= initial_delay")
        if self.backoff_factor < 1.0:
            raise ValueError("backoff_factor must be >= 1.0")
        if not 0.0 <= self.jitter <= 1.0:
            raise ValueError("jitter must be in [0.0, 1.0]")
        if self.max_retries is not None and self.max_retries < 0:
            raise ValueError("max_retries must be >= 0 or None")


@dataclass(slots=True)
class BotContext:
    """Runtime dependency container scoped to a single bot."""

    name: str
    config: BaseModel | None = None
    db: DatabaseManager | None = None
    logger: logging.LoggerAdapter[logging.Logger] | logging.Logger | None = None
    scheduler: SchedulerManager | None = None
    bot: Bot | None = None


@dataclass(slots=True)
class BackgroundTaskSpec:
    """Specification for an isolated asynchronous background task."""

    name: str
    coro_factory: Callable[[BotContext | None], Coroutine[Any, Any, None]]
    interval_seconds: float | None = None
    restart_on_error: bool = True
    restart_delay: float = 5.0

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("BackgroundTaskSpec.name must be non-empty")
        if self.interval_seconds is not None and self.interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0 when set")
        if self.restart_delay < 0:
            raise ValueError("restart_delay must be >= 0")


ErrorHandlerSpec = tuple[Any, Callable[..., Awaitable[Any]]]
DependencySpec = dict[str, Any] | Callable[[BotContext], dict[str, Any]]
LifecycleHook = Callable[[BotContext], Awaitable[None]]


@dataclass(slots=True)
class BotDefinition:
    """Declarative specification required to register and run a Telegram bot."""

    name: str
    token: SecretStr | str | None
    router: Router
    enabled: bool = True
    config: BaseModel | None = None
    dependencies: DependencySpec | None = None
    middlewares: Sequence[BaseMiddleware] = ()
    error_handlers: Sequence[ErrorHandlerSpec] = ()
    storage: BaseStorage | None = None
    default_properties: DefaultBotProperties | None = None
    restart_policy: RestartPolicy = field(default_factory=RestartPolicy)
    background_tasks: Sequence[BackgroundTaskSpec] = ()
    inject_db_session: bool = True
    polling_timeout: int = 30
    proxy: str | None = None
    on_startup: LifecycleHook | None = None
    on_shutdown: LifecycleHook | None = None


@dataclass(frozen=True, slots=True)
class BotStatus:
    """Read-only snapshot of a bot's runtime state and diagnostics."""

    name: str
    state: BotState
    enabled: bool
    restart_count: int = 0
    started_at: datetime | None = None
    last_error: str | None = None


@runtime_checkable
class BotRegistrar(Protocol):
    """Protocol implemented by components that register bots into a BotManager."""

    def register_all(self, manager: Any) -> None:
        """Register one or more bots with the given BotManager."""
