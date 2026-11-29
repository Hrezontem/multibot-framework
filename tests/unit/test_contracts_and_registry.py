"""Unit tests for framework contracts and BotRegistry validation."""

from __future__ import annotations

import pytest
from aiogram import Router

from framework.contracts import (
    BackgroundTaskSpec,
    BotDefinition,
    BotNotFoundError,
    BotRouterConflictError,
    DuplicateBotNameError,
    DuplicateBotTokenError,
    InvalidBotConfigError,
    RestartPolicy,
)
from framework.manager import BotRegistry

TOKEN_A = "1000001:AAHExampleTokenAlpha1234567890"
TOKEN_B = "2000002:AAHExampleTokenBeta12345678901"


def test_restart_policy_and_task_spec_validation() -> None:
    with pytest.raises(ValueError):
        RestartPolicy(initial_delay=10.0, max_delay=5.0)
    with pytest.raises(ValueError):
        RestartPolicy(jitter=1.5)
    with pytest.raises(ValueError):
        BackgroundTaskSpec(name=" ", coro_factory=lambda _ctx: None)  # type: ignore[arg-type, return-value]


def test_registry_enforces_unique_name_token_and_router() -> None:
    registry = BotRegistry()
    router_a = Router(name="a")
    router_b = Router(name="b")

    registry.register(BotDefinition(name="alpha", token=TOKEN_A, router=router_a))
    assert "alpha" in registry
    assert len(registry) == 1

    with pytest.raises(DuplicateBotNameError):
        registry.register(BotDefinition(name="alpha", token=TOKEN_B, router=router_b))

    with pytest.raises(DuplicateBotTokenError):
        registry.register(BotDefinition(name="beta", token=TOKEN_A, router=router_b))

    with pytest.raises(BotRouterConflictError):
        registry.register(BotDefinition(name="beta", token=TOKEN_B, router=router_a))

    with pytest.raises(InvalidBotConfigError):
        registry.register(BotDefinition(name="BadName", token=TOKEN_B, router=router_b))

    with pytest.raises(InvalidBotConfigError):
        registry.register(BotDefinition(name="beta", token="not-a-token", router=router_b))

    disabled_def = BotDefinition(name="gamma", token=None, router=router_b, enabled=False)
    registry.register(disabled_def)
    assert registry.get("gamma").enabled is False

    with pytest.raises(BotNotFoundError):
        registry.get("missing")
