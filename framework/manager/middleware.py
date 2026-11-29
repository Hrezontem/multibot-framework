"""Internal aiogram middlewares for logging attribution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from framework.logging.context import bot_log_context


class LoggingContextMiddleware(BaseMiddleware):
    """Bind ``bot_name`` and ``component='handler'`` for every processed update."""

    def __init__(self, bot_name: str) -> None:
        self._bot_name = bot_name

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        with bot_log_context(self._bot_name, "handler"):
            return await handler(event, data)
