"""Integration tests for MultiBot isolation: Dispatcher, Router, FSMStorage, workflow_data, and errors."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Chat, Message, Update, User

from framework.contracts import BotState, DuplicateBotNameError, DuplicateBotTokenError
from framework.logging.context import bot_name_var
from framework.manager import BotManager
from framework.scheduler import SchedulerManager

TOKEN_A = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_B = "2000002:AAHExampleTokenBeta12345678901"


class _FlowState(StatesGroup):
    step_one = State()


def _fake_bot_factory(sessions: list[AsyncMock]):
    def _factory(token: str, props: DefaultBotProperties | None) -> Bot:
        _ = (token, props)
        bot = MagicMock(spec=Bot)
        bot.id = 1000001 if token == TOKEN_A else 2000002
        bot.session = AsyncMock()
        bot.session.close = AsyncMock()
        sessions.append(bot.session)
        return bot

    return _factory


def _make_command_update(text: str, *, update_id: int = 1, user_id: int = 42, chat_id: int = 42) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(UTC),
            chat=Chat(id=chat_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
            text=text,
        ),
    )


async def test_multibot_isolation_dispatcher_router_fsm_and_workflow_data() -> None:
    sessions: list[AsyncMock] = []
    captured: list[tuple[str, str, str]] = []

    router_a = Router(name="alpha_router")
    router_b = Router(name="beta_router")

    @router_a.message(Command("ping"))
    async def alpha_ping(message: Message, state: FSMContext, role_tag: str) -> None:
        await state.set_state(_FlowState.step_one)
        await state.update_data(origin="alpha")
        captured.append(("alpha", bot_name_var.get(), role_tag))
        _ = message

    @router_b.message(Command("ping"))
    async def beta_ping(message: Message, state: FSMContext, role_tag: str) -> None:
        current_state = await state.get_state()
        data = await state.get_data()
        assert current_state is None
        assert data == {}
        captured.append(("beta", bot_name_var.get(), role_tag))
        _ = message

    @router_a.message(Command("boom"))
    async def alpha_boom(_message: Message) -> None:
        raise RuntimeError("handler crash in alpha")

    async def idle_polling(_dp: Dispatcher, _bot: Bot, _timeout: int) -> None:
        await asyncio.Future()

    scheduler = SchedulerManager()
    manager = BotManager(
        scheduler=scheduler,
        bot_factory=_fake_bot_factory(sessions),
        polling_runner=idle_polling,
    )
    manager.register(
        name="alpha",
        token=TOKEN_A,
        router=router_a,
        dependencies={"role_tag": "tag-alpha"},
    )
    manager.register(
        name="beta",
        token=TOKEN_B,
        router=router_b,
        dependencies={"role_tag": "tag-beta"},
    )

    with pytest.raises(DuplicateBotNameError):
        manager.register(name="alpha", token="3000003:AAHExampleTokenGamma1234567890", router=Router())
    with pytest.raises(DuplicateBotTokenError):
        manager.register(name="gamma", token=TOKEN_A, router=Router())

    await manager.start_all()
    try:
        await asyncio.sleep(0.05)

        sup_a = manager._supervisors["alpha"]
        sup_b = manager._supervisors["beta"]
        assert sup_a._dp is not None and sup_b._dp is not None
        assert sup_a._bot is not None and sup_b._bot is not None
        assert sup_a._dp is not sup_b._dp
        assert sup_a._dp.storage is not sup_b._dp.storage

        # Feed /ping to both bots with identical user_id/chat_id -> FSM storage must stay isolated
        await sup_a._dp.feed_update(sup_a._bot, _make_command_update("/ping", update_id=1))
        await sup_b._dp.feed_update(sup_b._bot, _make_command_update("/ping", update_id=2))

        # Unhandled handler exception in alpha propagates from feed_update, without affecting beta
        with pytest.raises(RuntimeError, match="handler crash in alpha"):
            await sup_a._dp.feed_update(sup_a._bot, _make_command_update("/boom", update_id=3))
        await sup_b._dp.feed_update(sup_b._bot, _make_command_update("/ping", update_id=4))

        assert captured == [
            ("alpha", "alpha", "tag-alpha"),
            ("beta", "beta", "tag-beta"),
            ("beta", "beta", "tag-beta"),
        ]
        assert manager.get_status("alpha").state == BotState.RUNNING
        assert manager.get_status("beta").state == BotState.RUNNING

        # Independent stop & restart of alpha while beta stays RUNNING
        await manager.stop_bot("alpha", timeout=2.0)
        assert manager.get_status("alpha").state == BotState.STOPPED
        assert manager.get_status("beta").state == BotState.RUNNING

        await manager.restart_bot("alpha", timeout=2.0)
        await asyncio.sleep(0.05)
        assert manager.get_status("alpha").state == BotState.RUNNING
        assert manager.get_status("beta").state == BotState.RUNNING
    finally:
        await manager.stop_all(timeout=2.0)
    assert all(session.close.await_count == 1 for session in sessions)
