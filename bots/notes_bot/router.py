"""Notes Bot router with FSM flow and PostgreSQL storage."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bots.notes_bot.config import NotesBotSettings
from bots.notes_bot.models import NoteItem
from framework import BotContext, BotManager


class NoteForm(StatesGroup):
    """FSM states for interactive note creation."""

    waiting_text = State()


async def _save_note(
    session: AsyncSession,
    *,
    user_id: int,
    text: str,
    max_notes: int,
) -> tuple[bool, int]:
    count = int(
        await session.scalar(
            select(func.count()).select_from(NoteItem).where(NoteItem.telegram_id == user_id)
        )
        or 0
    )
    if count >= max_notes:
        return False, count
    session.add(NoteItem(telegram_id=user_id, content=text[:500]))
    await session.flush()
    return True, count + 1


def create_notes_router() -> Router:
    """Create a fresh Router for Notes Bot."""
    router = Router(name="notes_bot")

    @router.message(CommandStart())
    async def cmd_start(message: Message) -> None:
        await message.answer(
            "Привет! Я Notes Bot (заметки + FSM + PostgreSQL).\n"
            "Команды:\n"
            "/new — создать заметку по шагам\n"
            "/add <текст> — быстро добавить заметку\n"
            "/list — показать заметки\n"
            "/clear — удалить все заметки\n"
            "/cancel — отменить ввод"
        )

    @router.message(Command("cancel"))
    async def cmd_cancel(message: Message, state: FSMContext) -> None:
        await state.clear()
        await message.answer("Ввод отменён.")

    @router.message(Command("new"))
    async def cmd_new(message: Message, state: FSMContext) -> None:
        await state.set_state(NoteForm.waiting_text)
        await message.answer("Отправь текст новой заметки (или /cancel для отмены):")

    @router.message(NoteForm.waiting_text, F.text)
    async def handle_note_input(
        message: Message,
        state: FSMContext,
        session: AsyncSession,
        bot_config: NotesBotSettings,
    ) -> None:
        if message.from_user is None or message.text is None:
            return
        saved, total = await _save_note(
            session,
            user_id=message.from_user.id,
            text=message.text,
            max_notes=bot_config.max_notes_per_user,
        )
        await state.clear()
        if not saved:
            await message.answer(f"Достигнут лимит ({bot_config.max_notes_per_user} заметок).")
            return
        await message.answer(f"Заметка сохранена. Всего заметок: {total}")

    @router.message(Command("add"))
    async def cmd_add(
        message: Message,
        command: CommandObject,
        session: AsyncSession,
        bot_config: NotesBotSettings,
    ) -> None:
        if message.from_user is None:
            return
        text = (command.args or "").strip()
        if not text:
            await message.answer("Использование: /add текст заметки")
            return
        saved, total = await _save_note(
            session,
            user_id=message.from_user.id,
            text=text,
            max_notes=bot_config.max_notes_per_user,
        )
        if not saved:
            await message.answer(f"Достигнут лимит ({bot_config.max_notes_per_user} заметок).")
            return
        await message.answer(f"Добавлено. Всего заметок: {total}")

    @router.message(Command("list"))
    async def cmd_list(
        message: Message,
        session: AsyncSession,
        bot_context: BotContext,
    ) -> None:
        if message.from_user is None:
            return
        notes = list(
            (
                await session.scalars(
                    select(NoteItem)
                    .where(NoteItem.telegram_id == message.from_user.id)
                    .order_by(NoteItem.id.asc())
                )
            ).all()
        )
        if bot_context.logger is not None:
            bot_context.logger.info("Listed %d notes for user=%s", len(notes), message.from_user.id)
        if not notes:
            await message.answer("Список заметок пуст.")
            return
        lines = [f"{idx}. {item.content}" for idx, item in enumerate(notes, start=1)]
        await message.answer("Ваши заметки:\n" + "\n".join(lines))

    @router.message(Command("clear"))
    async def cmd_clear(message: Message, session: AsyncSession) -> None:
        if message.from_user is None:
            return
        await session.execute(
            delete(NoteItem).where(NoteItem.telegram_id == message.from_user.id)
        )
        await message.answer("Все заметки удалены.")

    return router


def register_notes_bot(
    manager: BotManager,
    *,
    settings: NotesBotSettings | None = None,
) -> None:
    """Register Notes Bot via public BotManager API."""
    cfg = settings or NotesBotSettings()
    manager.register(
        name="notes_bot",
        token=cfg.token,
        router=create_notes_router(),
        enabled=cfg.enabled,
        config=cfg,
        inject_db_session=True,
    )
