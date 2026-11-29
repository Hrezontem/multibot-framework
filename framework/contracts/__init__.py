"""Public contracts, state models, and exceptions for MultiBot Framework."""

from framework.contracts.exceptions import (
    BotNotFoundError,
    BotRouterConflictError,
    BotStateError,
    DuplicateBotNameError,
    DuplicateBotTokenError,
    FrameworkError,
    InvalidBotConfigError,
)
from framework.contracts.models import (
    BackgroundTaskSpec,
    BotContext,
    BotDefinition,
    BotRegistrar,
    BotState,
    BotStatus,
    DependencySpec,
    ErrorHandlerSpec,
    LifecycleHook,
    RestartPolicy,
)

__all__ = [
    "BackgroundTaskSpec",
    "BotContext",
    "BotDefinition",
    "BotNotFoundError",
    "BotRegistrar",
    "BotRouterConflictError",
    "BotState",
    "BotStateError",
    "BotStatus",
    "DependencySpec",
    "DuplicateBotNameError",
    "DuplicateBotTokenError",
    "ErrorHandlerSpec",
    "FrameworkError",
    "InvalidBotConfigError",
    "LifecycleHook",
    "RestartPolicy",
]
