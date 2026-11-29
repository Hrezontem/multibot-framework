"""aiogram middleware injecting DatabaseManager and transactional AsyncSession."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject

from framework.database.manager import DatabaseManager


class DbSessionMiddleware(BaseMiddleware):
    """Inject ``db`` and per-update transactional ``session`` into handler data."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        data["db"] = self._db
        async with self._db.transaction() as session:
            data["session"] = session
            return await handler(event, data)
