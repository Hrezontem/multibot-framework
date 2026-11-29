"""Integration tests for Example Bot and adding a second bot via public API only."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart
from aiogram.types import Chat, Message, Update, User
from sqlalchemy import delete, select

from bots.example_bot import ExampleBotSettings, ExampleUser, register_example_bot
from framework import BotContext, BotManager, BotState, DatabaseManager, DatabaseSettings, SchedulerManager

pytestmark = pytest.mark.integration

TOKEN_EXAMPLE = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_SECOND = "2000002:AAHExampleTokenBeta12345678901"


def _live_db_settings() -> DatabaseSettings:
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    if host == "localhost":
        host = "127.0.0.1"
    return DatabaseSettings(postgres_host=host)


def _fake_bot_factory(sessions: list[AsyncMock]):
    def _factory(token: str, _props: DefaultBotProperties | None) -> Bot:
        bot = MagicMock(spec=Bot)
        bot.id = 1000001 if token == TOKEN_EXAMPLE else 2000002
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    return _factory


def _start_update(*, update_id: int, user_id: int, username: str) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(UTC),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Tester", username=username),
            text="/start",
        ),
    )


async def test_example_bot_and_second_bot_via_public_api_with_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = DatabaseManager(_live_db_settings())
    sessions: list[AsyncMock] = []
    sent_messages: list[tuple[str, str]] = []
    second_bot_calls: list[str] = []

    async def idle_polling(_dp: Dispatcher, _bot: Bot, _timeout: int) -> None:
        await asyncio.Future()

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
            await session.execute(delete(ExampleUser).where(ExampleUser.telegram_id == 999001))

        # 1. Register Example Bot via public API
        example_settings = ExampleBotSettings(
            _env_file=None,
            enabled=True,
            token=TOKEN_EXAMPLE,
            greeting="Welcome!",
            heartbeat_interval=0.05,
        )
        register_example_bot(manager, settings=example_settings)

        # 2. Register an independent second bot purely via public API (no core changes)
        second_router = Router(name="second_bot_router")

        @second_router.message(CommandStart())
        async def second_start(_message: Message, bot_context: BotContext, custom_dep: str) -> None:
            second_bot_calls.append(f"{bot_context.name}:{custom_dep}")

        manager.register(
            name="second_bot",
            token=TOKEN_SECOND,
            router=second_router,
            dependencies={"custom_dep": "independent-di"},
            inject_db_session=False,
        )

        # Capture Message.answer calls without calling live Telegram API
        async def fake_answer(self: Message, text: str, **_kwargs: object) -> MagicMock:
            sent_messages.append((str(self.chat.id), text))
            return MagicMock()

        monkeypatch.setattr(Message, "answer", fake_answer)

        await manager.start_all()
        await asyncio.sleep(0.08)

        assert manager.get_status("example_bot").state == BotState.RUNNING
        assert manager.get_status("second_bot").state == BotState.RUNNING
        assert "example_bot:stats_heartbeat" in scheduler.list_active_tasks(owner="example_bot")

        sup_ex = manager._supervisors["example_bot"]
        sup_sec = manager._supervisors["second_bot"]
        assert sup_ex._dp is not None and sup_ex._bot is not None
        assert sup_sec._dp is not None and sup_sec._bot is not None

        # Dispatch /start twice to Example Bot -> persists & increments starts_count in PostgreSQL
        await sup_ex._dp.feed_update(
            sup_ex._bot,
            _start_update(update_id=1, user_id=999001, username="tester_one"),
        )
        await sup_ex._dp.feed_update(
            sup_ex._bot,
            _start_update(update_id=2, user_id=999001, username="tester_one"),
        )

        # Dispatch /start to second bot
        await sup_sec._dp.feed_update(
            sup_sec._bot,
            _start_update(update_id=3, user_id=999002, username="tester_two"),
        )

        assert len(sent_messages) == 2
        assert "Welcome!" in sent_messages[0][1]
        assert "Your /start count: 1" in sent_messages[0][1]
        assert "Your /start count: 2" in sent_messages[1][1]
        assert second_bot_calls == ["second_bot:independent-di"]

        async with db.session() as session:
            user = await session.scalar(
                select(ExampleUser).where(ExampleUser.telegram_id == 999001)
            )
            assert user is not None
            assert user.starts_count == 2
            assert user.username == "tester_one"
    finally:
        await manager.stop_all(timeout=2.0)
        await scheduler.stop_all(timeout=2.0)
        async with db.transaction() as session:
            await session.execute(delete(ExampleUser).where(ExampleUser.telegram_id == 999001))
        await db.dispose()
        assert all(s.close.await_count == 1 for s in sessions)
