"""Framework exception hierarchy."""

from __future__ import annotations


class FrameworkError(Exception):
    """Base exception for all MultiBot Framework errors."""


class InvalidBotConfigError(FrameworkError, ValueError):
    """Raised when a bot definition or configuration is invalid."""


class DuplicateBotNameError(InvalidBotConfigError):
    """Raised when registering two bots with the same name."""


class DuplicateBotTokenError(InvalidBotConfigError):
    """Raised when registering two bots with the same Telegram token."""


class BotRouterConflictError(InvalidBotConfigError):
    """Raised when a Router is invalid or already attached to another Dispatcher/Router."""


class BotNotFoundError(FrameworkError, KeyError):
    """Raised when referencing a bot name that is not registered."""


class BotStateError(FrameworkError, RuntimeError):
    """Raised when an operation is invalid for the bot's current lifecycle state."""
