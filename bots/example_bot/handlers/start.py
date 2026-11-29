"""Handlers for Example Bot commands."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bots.example_bot.config import ExampleBotSettings
from bots.example_bot.services import ExampleUserService
from framework import BotContext


def build_start_router() -> Router:
    """Create a fresh Router containing Example Bot ``/start`` handlers."""
    router = Router(name="example_bot_start")

    @router.message(CommandStart())
    async def handle_start(
        message: Message,
        session: AsyncSession,
        bot_context: BotContext,
        bot_config: ExampleBotSettings,
        user_service: ExampleUserService,
    ) -> None:
        """Handle ``/start`` using injected DB session, config, context logger, and service."""
        from_user = message.from_user
        if from_user is None:
            return

        user = await user_service.record_start(
            session,
            telegram_id=from_user.id,
            username=from_user.username,
            first_name=from_user.first_name,
        )
        if bot_context.logger is not None:
            bot_context.logger.info(
                "Processed /start for telegram_id=%s (starts_count=%d)",
                from_user.id,
                user.starts_count,
            )

        await message.answer(
            f"{bot_config.greeting}\n"
            f"Bot: {bot_context.name}\n"
            f"Your /start count: {user.starts_count}"
        )

    return router
