"""Isolated per-bot runtime supervisor with backoff and graceful shutdown."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError, TelegramServerError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.token import TokenValidationError
from aiohttp_socks import ProxyConnectionError, ProxyError, ProxyTimeoutError

from framework.contracts.exceptions import BotStateError, InvalidBotConfigError
from framework.contracts.models import BotContext, BotDefinition, BotState, BotStatus
from framework.database.manager import DatabaseManager
from framework.database.middleware import DbSessionMiddleware
from framework.logging.context import bot_log_context
from framework.logging.setup import get_bot_logger
from framework.manager.middleware import LoggingContextMiddleware
from framework.manager.registry import extract_token
from framework.network.proxy import (
    ProxyResolver,
    build_proxy_resolver,
    extract_bot_proxy,
    mask_proxy_url,
    sanitize_proxy_credentials,
)
from framework.network.telegram_session import TelegramSessionFactory, build_telegram_session
from framework.scheduler.manager import SchedulerManager

logger = logging.getLogger("framework.manager")

BotFactory = Callable[[str, DefaultBotProperties | None], Bot]
PollingRunner = Callable[[Dispatcher, Bot, int], Awaitable[None]]

_FATAL_BASE_ERRORS = (TelegramUnauthorizedError, TokenValidationError, InvalidBotConfigError, ValueError)
_TRANSIENT_ERRORS = (
    TelegramNetworkError,
    TelegramServerError,
    aiohttp.ClientError,
    TimeoutError,
    OSError,
    ProxyConnectionError,
    ProxyTimeoutError,
)
_HEALTHY_UPTIME_RESET_SECONDS = 30.0


def _is_transient_error(exc: Exception) -> bool:
    return isinstance(exc, _TRANSIENT_ERRORS)


def _is_fatal_error(exc: Exception) -> bool:
    if isinstance(exc, _FATAL_BASE_ERRORS):
        return True
    # ProxyError subclasses ProxyConnectionError/ProxyTimeoutError are transient; other ProxyErrors
    # (e.g. proxy authentication / protocol configuration failures) should not spin-loop.
    return isinstance(exc, ProxyError) and not isinstance(
        exc, (ProxyConnectionError, ProxyTimeoutError)
    )


async def _default_polling_runner(dp: Dispatcher, bot: Bot, polling_timeout: int) -> None:
    await dp.start_polling(
        bot,
        handle_signals=False,
        polling_timeout=polling_timeout,
    )


class BotSupervisor:
    """Manages an independent Bot/Dispatcher polling task and its recovery policy."""

    def __init__(
        self,
        definition: BotDefinition,
        *,
        db: DatabaseManager | None = None,
        scheduler: SchedulerManager | None = None,
        proxy_resolver: ProxyResolver | None = None,
        telegram_proxy: str | None = None,
        bot_factory: BotFactory | None = None,
        polling_runner: PollingRunner | None = None,
    ) -> None:
        self._definition = definition
        self._db = db
        self._scheduler = scheduler
        self._proxy_resolver = build_proxy_resolver(proxy_resolver, telegram_proxy)
        self._session_factory = TelegramSessionFactory(self._proxy_resolver)
        self._custom_bot_factory = bot_factory
        self._polling_runner = polling_runner or _default_polling_runner

        self._state: BotState = BotState.REGISTERED if definition.enabled else BotState.DISABLED
        self._restart_count: int = 0
        self._started_at: datetime | None = None
        self._last_error: str | None = None

        self._dp: Dispatcher | None = None
        self._bot: Bot | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._bot_logger = get_bot_logger(definition.name, "bot")

    @property
    def name(self) -> str:
        return self._definition.name

    @property
    def state(self) -> BotState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> BotStatus:
        """Return an immutable snapshot of current bot status."""
        return BotStatus(
            name=self._definition.name,
            state=self._state,
            enabled=self._definition.enabled,
            restart_count=self._restart_count,
            started_at=self._started_at,
            last_error=self._last_error,
        )

    async def start(self) -> None:
        """Start this bot's isolated supervisor task."""
        if not self._definition.enabled:
            raise BotStateError(f"Bot {self.name!r} is disabled and cannot be started")
        if self.is_active:
            return

        self._stop_event.clear()
        self._state = BotState.STARTING
        self._last_error = None

        context = self._make_context()
        if self._dp is None:
            self._dp = self._build_dispatcher(context)
        else:
            self._refresh_dispatcher_context(self._dp, context)

        if self._scheduler is not None and self._definition.background_tasks:
            self._scheduler.start_owner_tasks(self.name, context=context)

        self._task = asyncio.create_task(
            self._run_loop(context),
            name=f"bot:{self.name}",
        )

    async def stop(self, timeout: float = 10.0) -> None:
        """Stop polling, bot-scoped background tasks, and close HTTP session."""
        if not self._definition.enabled and not self.is_active:
            return

        self._stop_event.set()
        if self._state not in (BotState.FAILED, BotState.DISABLED, BotState.STOPPED):
            self._state = BotState.STOPPING

        wait_timeout = timeout
        if self._dp is not None and self.is_active:
            try:
                await self._dp.stop_polling()
            except RuntimeError:
                # Dispatcher is not polling (e.g. backoff sleep or custom test runner).
                wait_timeout = min(timeout, 0.2)

        if self._task is not None:
            done, pending = await asyncio.wait({self._task}, timeout=wait_timeout)
            if pending:
                self._task.cancel()
                done_after_cancel, _ = await asyncio.wait({self._task}, timeout=2.0)
                done = done | done_after_cancel
            for finished in done:
                self._consume_task_result(finished)
            self._task = None

        if self._scheduler is not None and self._definition.background_tasks:
            await self._scheduler.stop_owner_tasks(self.name, timeout=timeout)

        if self._state == BotState.STOPPING:
            self._state = BotState.STOPPED

    async def restart(self, timeout: float = 10.0) -> None:
        """Perform a controlled stop and start of this bot only."""
        if not self._definition.enabled:
            raise BotStateError(f"Bot {self.name!r} is disabled and cannot be restarted")
        await self.stop(timeout=timeout)
        self._restart_count += 1
        await self.start()

    def _make_context(self) -> BotContext:
        return BotContext(
            name=self._definition.name,
            config=self._definition.config,
            db=self._db,
            logger=self._bot_logger,
            scheduler=self._scheduler,
        )

    def _build_dispatcher(self, context: BotContext) -> Dispatcher:
        dp = Dispatcher(storage=self._definition.storage or MemoryStorage())
        dp.update.outer_middleware(LoggingContextMiddleware(self.name))
        if self._db is not None and self._definition.inject_db_session:
            dp.update.outer_middleware(DbSessionMiddleware(self._db))

        for middleware in self._definition.middlewares:
            dp.update.middleware(middleware)

        for filter_spec, handler in self._definition.error_handlers:
            if filter_spec is None:
                dp.errors.register(handler)
            else:
                dp.errors.register(handler, filter_spec)

        self._refresh_dispatcher_context(dp, context)
        dp.include_router(self._definition.router)
        return dp

    def _refresh_dispatcher_context(self, dp: Dispatcher, context: BotContext) -> None:
        dp.workflow_data["bot_context"] = context
        if self._definition.config is not None:
            dp.workflow_data["bot_config"] = self._definition.config
        if self._db is not None:
            dp.workflow_data["db"] = self._db

        deps = self._definition.dependencies
        resolved = deps(context) if callable(deps) else deps
        if resolved:
            dp.workflow_data.update(resolved)

    async def _run_loop(self, context: BotContext) -> None:
        assert self._dp is not None
        policy = self._definition.restart_policy
        attempt = 0

        with bot_log_context(self.name, "supervisor"):
            while not self._stop_event.is_set():
                raw_token = extract_token(self._definition.token)
                bot_proxy = extract_bot_proxy(self._definition.proxy, self._definition.config)
                session: AiohttpSession | None = None
                bot: Bot | None = None
                started_hook_ok = False
                attempt_started_at = time.monotonic()

                try:
                    resolved_proxy = self._session_factory.resolve_proxy(
                        self.name,
                        bot_proxy=bot_proxy,
                    )
                    if self._custom_bot_factory is not None:
                        bot = self._custom_bot_factory(raw_token, self._definition.default_properties)
                    else:
                        session = self._session_factory.create_session(
                            self.name,
                            bot_proxy=bot_proxy,
                        )
                        bot = Bot(
                            token=raw_token,
                            session=session,
                            default=self._definition.default_properties,
                        )
                    self._bot = bot
                    context.bot = bot

                    if self._definition.on_startup is not None:
                        await self._definition.on_startup(context)
                    started_hook_ok = True

                    self._state = BotState.RUNNING
                    self._started_at = datetime.now(UTC)
                    self._last_error = None
                    attempt_started_at = time.monotonic()
                    logger.info(
                        "Bot polling started (proxy_mode=%s, proxy=%s)",
                        self._proxy_resolver.mode.value,
                        mask_proxy_url(resolved_proxy) or "direct",
                    )

                    await self._polling_runner(self._dp, bot, self._definition.polling_timeout)
                    if not self._stop_event.is_set():
                        self._state = BotState.STOPPED
                        logger.info("Bot polling exited cleanly")
                    break
                except asyncio.CancelledError:
                    self._state = BotState.STOPPED
                    logger.info("Bot polling cancelled")
                    raise
                except Exception as exc:
                    sanitized_err = sanitize_proxy_credentials(f"{type(exc).__name__}: {exc}")
                    self._last_error = sanitized_err

                    if _is_fatal_error(exc):
                        self._state = BotState.FAILED
                        logger.error("Fatal bot error; stopping retries: %s", sanitized_err)
                        break

                    is_transient = _is_transient_error(exc)
                    if time.monotonic() - attempt_started_at >= _HEALTHY_UPTIME_RESET_SECONDS:
                        attempt = 0
                    if not policy.enabled or (
                        policy.max_retries is not None and attempt >= policy.max_retries
                    ):
                        self._state = BotState.FAILED
                        logger.exception(
                            "Bot failed permanently (transient=%s, attempt=%d)",
                            is_transient,
                            attempt,
                        )
                        break

                    delay = self._compute_backoff(attempt)
                    attempt += 1
                    self._restart_count += 1
                    self._state = BotState.BACKOFF
                    logger.warning(
                        "Bot polling error (transient=%s, attempt=%d); retrying in %.2fs: %s",
                        is_transient,
                        attempt,
                        delay,
                        sanitized_err,
                    )
                    if await self._sleep_until_stop(delay):
                        self._state = BotState.STOPPED
                        break
                finally:
                    if started_hook_ok and self._definition.on_shutdown is not None:
                        try:
                            await self._definition.on_shutdown(context)
                        except Exception:
                            logger.exception("Error in bot on_shutdown hook")
                    session_to_close = bot.session if bot is not None else session
                    if session_to_close is not None:
                        try:
                            await session_to_close.close()
                        except Exception:
                            logger.exception("Error closing bot HTTP session")
                    context.bot = None
                    self._bot = None

    def _compute_backoff(self, attempt: int) -> float:
        policy = self._definition.restart_policy
        base = min(policy.max_delay, policy.initial_delay * (policy.backoff_factor ** attempt))
        if policy.jitter <= 0 or base <= 0:
            return base
        spread = base * policy.jitter
        return max(0.0, base + random.uniform(-spread, spread))

    async def _sleep_until_stop(self, delay: float) -> bool:
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
            return True
        except TimeoutError:
            return False

    def _consume_task_result(self, task: asyncio.Task[None]) -> None:
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Unhandled exception from bot supervisor task")
