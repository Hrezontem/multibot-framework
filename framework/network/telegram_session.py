"""Centralized creation of isolated aiogram AiohttpSession and Bot instances."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession

from framework.network.proxy import ProxyResolver

logger = logging.getLogger("framework.network")


def build_telegram_session(proxy: str | None = None) -> AiohttpSession:
    """Create a dedicated AiohttpSession, optionally configured with a proxy URL."""
    if proxy:
        return AiohttpSession(proxy=proxy)
    return AiohttpSession()


def _cleanup_unattached_session(session: AiohttpSession) -> None:
    """Best-effort cleanup if ``Bot(...)`` fails after session creation."""
    underlying = getattr(session, "_session", None)
    if underlying is None or getattr(underlying, "closed", True):
        return
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(session.close())
    except RuntimeError:
        logger.debug("No running event loop to close unattached AiohttpSession")


class TelegramSessionFactory:
    """Builds independent AiohttpSession and Bot instances using ProxyResolver."""

    def __init__(self, resolver: ProxyResolver | None = None) -> None:
        self._resolver = resolver or ProxyResolver()

    @property
    def resolver(self) -> ProxyResolver:
        """Return the ProxyResolver bound to this factory."""
        return self._resolver

    def resolve_proxy(self, bot_name: str, *, bot_proxy: str | None = None) -> str | None:
        """Return the effective proxy URL for ``bot_name``."""
        return self._resolver.resolve(bot_name, bot_proxy=bot_proxy)

    def create_session(self, bot_name: str, *, bot_proxy: str | None = None) -> AiohttpSession:
        """Create a fresh, isolated AiohttpSession for ``bot_name``."""
        proxy = self.resolve_proxy(bot_name, bot_proxy=bot_proxy)
        return build_telegram_session(proxy)

    def create_bot(
        self,
        token: str,
        *,
        bot_name: str,
        bot_proxy: str | None = None,
        default_properties: DefaultBotProperties | None = None,
    ) -> Bot:
        """Create an isolated ``aiogram.Bot`` with a dedicated AiohttpSession."""
        session = self.create_session(bot_name, bot_proxy=bot_proxy)
        try:
            return Bot(token=token, session=session, default=default_properties)
        except Exception:
            _cleanup_unattached_session(session)
            raise
