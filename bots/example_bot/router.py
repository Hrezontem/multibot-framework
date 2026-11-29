"""Router assembly and public registration for Example Bot."""

from __future__ import annotations

from aiogram import Router

from bots.example_bot.config import ExampleBotSettings
from bots.example_bot.handlers import build_start_router
from bots.example_bot.services import ExampleUserService
from bots.example_bot.tasks import build_background_tasks
from framework import BotManager


def create_example_router() -> Router:
    """Create a fresh root Router for Example Bot."""
    router = Router(name="example_bot")
    router.include_router(build_start_router())
    return router


def register_example_bot(
    manager: BotManager,
    *,
    settings: ExampleBotSettings | None = None,
    router: Router | None = None,
) -> None:
    """Register Example Bot using solely the public BotManager API."""
    cfg = settings or ExampleBotSettings()
    manager.register(
        name="example_bot",
        token=cfg.token,
        router=router or create_example_router(),
        enabled=cfg.enabled,
        config=cfg,
        dependencies={"user_service": ExampleUserService()},
        background_tasks=build_background_tasks(cfg.heartbeat_interval),
        inject_db_session=True,
    )
