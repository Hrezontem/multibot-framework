"""Integration tests for echo_bot, notes_bot, and counter_bot running concurrently."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from sqlalchemy import delete, select

from bots.counter_bot import ChatCounter, CounterBotSettings, register_counter_bot
from bots.echo_bot import EchoBotSettings, EchoStat, register_echo_bot
from bots.notes_bot import NoteItem, NotesBotSettings, register_notes_bot
from framework import BotManager, BotState, DatabaseManager, DatabaseSettings, SchedulerManager

pytestmark = pytest.mark.integration

TOK_ECHO = "1000001:AAHTestTokenEchoBot123456789012"
TOK_NOTES = "2000002:AAHTestTokenNotesBot12345678901"
TOK_COUNTER = "3000003:AAHTestTokenCounterBot123456789"


def _live_db_settings() -> DatabaseSettings:
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    if host == "localhost":
        host = "127.0.0.1"
    return DatabaseSettings(postgres_host=host)


def _fake_bot_factory(sessions: list[AsyncMock]):
    def _factory(token: str, _props: DefaultBotProperties | None) -> Bot:
        bot = MagicMock(spec=Bot)
        bot.id = int(token.split(":")[0])
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    return _factory


def _msg_update(text: str, *, update_id: int, user_id: int = 888001) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(UTC),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
            text=text,
        ),
    )


def _cb_update(data: str, *, update_id: int, user_id: int = 888001) -> Update:
    return Update(
        update_id=update_id,
        callback_query=CallbackQuery(
            id=f"cbq_{update_id}",
            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
            chat_instance="ci_1",
            data=data,
            message=Message(
                message_id=50,
                date=datetime.now(UTC),
                chat=Chat(id=user_id, type="private"),
                text="counter",
            ),
        ),
    )


async def test_three_bots_concurrent_flows_and_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    db = DatabaseManager(_live_db_settings())
    sessions: list[AsyncMock] = []
    replies: list[str] = []
    edited: list[str] = []

    async def idle_polling(_dp: Dispatcher, _bot: Bot, _timeout: int) -> None:
        await asyncio.Future()

    async def fake_answer(self: Message, text: str, **_kwargs: object) -> MagicMock:
        _ = self
        replies.append(text)
        return MagicMock()

    async def fake_edit_text(self: Message, text: str, **_kwargs: object) -> MagicMock:
        _ = self
        edited.append(text)
        return MagicMock()

    async def fake_cb_answer(self: CallbackQuery, text: str | None = None, **_kwargs: object) -> bool:
        _ = (self, text)
        return True

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(Message, "edit_text", fake_edit_text)
    monkeypatch.setattr(CallbackQuery, "answer", fake_cb_answer)

    scheduler = SchedulerManager()
    manager = BotManager(
        db=db,
        scheduler=scheduler,
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=idle_polling,
    )

    try:
        await db.wait_for_db(timeout=10.0, interval=1.0)
        project_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        env["POSTGRES_HOST"] = _live_db_settings().postgres_host
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=project_root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

        async with db.transaction() as session:
            await session.execute(delete(EchoStat).where(EchoStat.telegram_id == 888001))
            await session.execute(delete(NoteItem).where(NoteItem.telegram_id == 888001))
            await session.execute(delete(ChatCounter).where(ChatCounter.chat_id == 888001))

        register_echo_bot(manager, settings=EchoBotSettings(_env_file=None, enabled=True, token=TOK_ECHO))
        register_notes_bot(manager, settings=NotesBotSettings(_env_file=None, enabled=True, token=TOK_NOTES))
        register_counter_bot(
            manager,
            settings=CounterBotSettings(_env_file=None, enabled=True, token=TOK_COUNTER, heartbeat_interval=60.0),
        )

        await manager.start_all()
        await asyncio.sleep(0.05)

        for name in ("echo_bot", "notes_bot", "counter_bot"):
            assert manager.get_status(name).state == BotState.RUNNING

        dp_echo = manager._supervisors["echo_bot"]._dp
        bot_echo = manager._supervisors["echo_bot"]._bot
        dp_notes = manager._supervisors["notes_bot"]._dp
        bot_notes = manager._supervisors["notes_bot"]._bot
        dp_cnt = manager._supervisors["counter_bot"]._dp
        bot_cnt = manager._supervisors["counter_bot"]._bot
        assert dp_echo and bot_echo and dp_notes and bot_notes and dp_cnt and bot_cnt

        # 1. Echo bot flow
        await dp_echo.feed_update(bot_echo, _msg_update("hello multibot", update_id=1))
        await dp_echo.feed_update(bot_echo, _msg_update("/stats", update_id=2))
        assert any("Echo: hello multibot" in r for r in replies)
        assert any("Сообщений: 1" in r for r in replies)

        # 2. Notes bot FSM flow
        await dp_notes.feed_update(bot_notes, _msg_update("/new", update_id=3))
        await dp_notes.feed_update(bot_notes, _msg_update("Buy coffee", update_id=4))
        await dp_notes.feed_update(bot_notes, _msg_update("/list", update_id=5))
        assert any("1. Buy coffee" in r for r in replies)

        # 3. Counter bot command + inline callback flow
        await dp_cnt.feed_update(bot_cnt, _msg_update("/start", update_id=6))
        await dp_cnt.feed_update(bot_cnt, _cb_update("cb:inc", update_id=7))
        await dp_cnt.feed_update(bot_cnt, _cb_update("cb:inc", update_id=8))
        assert edited[-1] == "Счётчик чата: 2"

        async with db.session() as session:
            echo_row = await session.scalar(select(EchoStat).where(EchoStat.telegram_id == 888001))
            note_rows = list((await session.scalars(select(NoteItem).where(NoteItem.telegram_id == 888001))).all())
            cnt_row = await session.scalar(select(ChatCounter).where(ChatCounter.chat_id == 888001))
            assert echo_row is not None and echo_row.messages_count == 1
            assert len(note_rows) == 1 and note_rows[0].content == "Buy coffee"
            assert cnt_row is not None and cnt_row.value == 2
    finally:
        await manager.stop_all(timeout=2.0)
        await scheduler.stop_all(timeout=2.0)
        async with db.transaction() as session:
            await session.execute(delete(EchoStat).where(EchoStat.telegram_id == 888001))
            await session.execute(delete(NoteItem).where(NoteItem.telegram_id == 888001))
            await session.execute(delete(ChatCounter).where(ChatCounter.chat_id == 888001))
        await db.dispose()
        assert all(s.close.await_count == 1 for s in sessions)
