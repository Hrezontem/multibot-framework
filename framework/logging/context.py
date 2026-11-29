"""Async-safe ContextVar storage for current bot and component log attributes."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

bot_name_var: ContextVar[str] = ContextVar("bot_name", default="core")
component_var: ContextVar[str] = ContextVar("component", default="app")


@contextmanager
def bot_log_context(bot_name: str, component: str | None = None) -> Iterator[None]:
    """Temporarily bind ``bot_name`` (and optional ``component``) in async context."""
    bot_token = bot_name_var.set(bot_name)
    comp_token = component_var.set(component) if component is not None else None
    try:
        yield
    finally:
        # GeneratorExit during GC teardown can resume in a different Context.
        if comp_token is not None:
            try:
                component_var.reset(comp_token)
            except ValueError:
                pass
        try:
            bot_name_var.reset(bot_token)
        except ValueError:
            pass
