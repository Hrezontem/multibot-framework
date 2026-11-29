"""Echo Bot router and public registration."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bots.echo_bot.config import EchoBotSettings
from bots.echo_bot.models import EchoStat
from framework import BotContext, BotManager


def create_echo_router() -> Router:
    """Create a fresh Router for Echo Bot."""
    router = Router(name="echo_bot")

    @router.message(CommandStart())
    async def cmd_start(message: Message, bot_context: BotContext) -> None:
        _ = bot_context
        await message.answer(
            "Привет! Я Echo Bot.\n"
            "Отправь любой текст — я повторю его и сохраню статистику.\n"
            "Команда /stats покажет счётчик сообщений."
        )

    @router.message(Command("stats"))
    async def cmd_stats(message: Message, session: AsyncSession) -> None:
        if message.from_user is None:
            return
        stat = await session.scalar(
            select(EchoStat).where(EchoStat.telegram_id == message.from_user.id)
        )
        count = stat.messages_count if stat is not None else 0
        last = stat.last_text if stat and stat.last_text else "—"
        await message.answer(f"Сообщений: {count}\nПоследнее: {last}")

    @router.message(F.text & ~F.text.startswith("/"))
    async def handle_echo(
        message: Message,
        session: AsyncSession,
        bot_context: BotContext,
        bot_config: EchoBotSettings,
    ) -> None:
        if message.from_user is None or message.text is None:
            return
        stat = await session.scalar(
            select(EchoStat).where(EchoStat.telegram_id == message.from_user.id)
        )
        truncated = message.text[:500]
        if stat is None:
            stat = EchoStat(
                telegram_id=message.from_user.id,
                messages_count=1,
                last_text=truncated,
            )
            session.add(stat)
        else:
            stat.messages_count += 1
            stat.last_text = truncated
        await session.flush()

        if bot_context.logger is not None:
            bot_context.logger.info(
                "Echoed message #%d for user=%s",
                stat.messages_count,
                message.from_user.id,
            )
        await message.answer(f"{bot_config.prefix} {message.text}")

    return router


def register_echo_bot(
    manager: BotManager,
    *,
    settings: EchoBotSettings | None = None,
) -> None:
    """Register Echo Bot via public BotManager API."""
    cfg = settings or EchoBotSettings()
    manager.register(
        name="echo_bot",
        token=cfg.token,
        router=create_echo_router(),
        enabled=cfg.enabled,
        config=cfg,
        inject_db_session=True,
    )
