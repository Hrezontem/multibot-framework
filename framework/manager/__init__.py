"""Bot registration, isolated supervision, and multi-bot management."""

from framework.manager.manager import BotManager
from framework.manager.middleware import LoggingContextMiddleware
from framework.manager.registry import BotRegistry
from framework.manager.supervisor import (
    BotFactory,
    BotSupervisor,
    PollingRunner,
    build_telegram_session,
)

__all__ = [
    "BotFactory",
    "BotManager",
    "BotRegistry",
    "BotSupervisor",
    "LoggingContextMiddleware",
    "PollingRunner",
    "build_telegram_session",
]
