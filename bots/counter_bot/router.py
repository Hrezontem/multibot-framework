"""Counter Bot router, inline keyboards, background task, and registration."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bots.counter_bot.config import CounterBotSettings
from bots.counter_bot.models import ChatCounter
from framework import BackgroundTaskSpec, BotContext, BotManager


def _counter_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="-1", callback_data="cb:dec"),
                InlineKeyboardButton(text="+1", callback_data="cb:inc"),
                InlineKeyboardButton(text="Reset", callback_data="cb:reset"),
            ]
        ]
    )


async def _get_or_create_counter(session: AsyncSession, chat_id: int) -> ChatCounter:
    counter = await session.scalar(select(ChatCounter).where(ChatCounter.chat_id == chat_id))
    if counter is None:
        counter = ChatCounter(chat_id=chat_id, value=0)
        session.add(counter)
        await session.flush()
    return counter


async def _counter_heartbeat(ctx: BotContext | None) -> None:
    if ctx is None or ctx.db is None:
        return
    async with ctx.db.session() as session:
        total = int(await session.scalar(select(func.count()).select_from(ChatCounter)) or 0)
    if ctx.logger is not None:
        ctx.logger.info("Counter Bot active chats: total_counters=%d", total)


def create_counter_router() -> Router:
    """Create a fresh Router for Counter Bot."""
    router = Router(name="counter_bot")

    @router.message(CommandStart())
    @router.message(Command("value"))
    async def cmd_value(message: Message, session: AsyncSession) -> None:
        counter = await _get_or_create_counter(session, message.chat.id)
        await message.answer(
            f"Счётчик чата: {counter.value}\nКоманды: /inc, /dec, /reset, /value",
            reply_markup=_counter_keyboard(),
        )

    @router.message(Command("inc"))
    async def cmd_inc(message: Message, session: AsyncSession) -> None:
        counter = await _get_or_create_counter(session, message.chat.id)
        counter.value += 1
        await session.flush()
        await message.answer(f"Счётчик чата: {counter.value}", reply_markup=_counter_keyboard())

    @router.message(Command("dec"))
    async def cmd_dec(message: Message, session: AsyncSession) -> None:
        counter = await _get_or_create_counter(session, message.chat.id)
        counter.value -= 1
        await session.flush()
        await message.answer(f"Счётчик чата: {counter.value}", reply_markup=_counter_keyboard())

    @router.message(Command("reset"))
    async def cmd_reset(message: Message, session: AsyncSession) -> None:
        counter = await _get_or_create_counter(session, message.chat.id)
        counter.value = 0
        await session.flush()
        await message.answer("Счётчик сброшен: 0", reply_markup=_counter_keyboard())

    @router.callback_query(F.data.in_({"cb:inc", "cb:dec", "cb:reset"}))
    async def handle_callback(
        callback: CallbackQuery,
        session: AsyncSession,
        bot_context: BotContext,
    ) -> None:
        if callback.message is None:
            await callback.answer()
            return
        counter = await _get_or_create_counter(session, callback.message.chat.id)
        if callback.data == "cb:inc":
            counter.value += 1
        elif callback.data == "cb:dec":
            counter.value -= 1
        else:
            counter.value = 0
        await session.flush()

        if bot_context.logger is not None:
            bot_context.logger.info(
                "Counter updated chat=%s value=%d",
                callback.message.chat.id,
                counter.value,
            )
        await callback.message.edit_text(
            f"Счётчик чата: {counter.value}",
            reply_markup=_counter_keyboard(),
        )
        await callback.answer(f"Текущее значение: {counter.value}")

    return router


def register_counter_bot(
    manager: BotManager,
    *,
    settings: CounterBotSettings | None = None,
) -> None:
    """Register Counter Bot via public BotManager API."""
    cfg = settings or CounterBotSettings()
    manager.register(
        name="counter_bot",
        token=cfg.token,
        router=create_counter_router(),
        enabled=cfg.enabled,
        config=cfg,
        background_tasks=[
            BackgroundTaskSpec(
                name="counter_heartbeat",
                coro_factory=_counter_heartbeat,
                interval_seconds=cfg.heartbeat_interval,
                restart_on_error=True,
                restart_delay=10.0,
            )
        ],
        inject_db_session=True,
    )
