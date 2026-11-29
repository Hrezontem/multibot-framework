"""Async PostgreSQL engine, pool, session factory, and health check manager."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from framework.config.settings import DatabaseSettings
from framework.logging.context import bot_log_context

logger = logging.getLogger("framework.database")


class DatabaseConnectionError(RuntimeError):
    """Raised when PostgreSQL cannot be reached within the configured timeout."""


class DatabaseManager:
    """Manages a single AsyncEngine, connection pool, and AsyncSession lifecycle."""

    def __init__(
        self,
        settings: DatabaseSettings,
        *,
        engine: AsyncEngine | None = None,
    ) -> None:
        self._settings = settings
        self._engine: AsyncEngine = engine or create_async_engine(
            settings.async_dsn,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_pre_ping=True,
            echo=settings.db_echo,
        )
        self._session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            bind=self._engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )

    @property
    def engine(self) -> AsyncEngine:
        """Return the underlying SQLAlchemy AsyncEngine."""
        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """Return the configured async session factory."""
        return self._session_factory

    async def check_connection(self) -> None:
        """Verify PostgreSQL connectivity by executing ``SELECT 1``."""
        async with self._engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def wait_for_db(self, timeout: float = 30.0, interval: float = 2.0) -> None:
        """Wait until PostgreSQL accepts connections or raise DatabaseConnectionError."""
        deadline = time.monotonic() + timeout
        attempt = 0
        last_error: Exception | None = None

        with bot_log_context("core", "database"):
            while True:
                attempt += 1
                try:
                    await self.check_connection()
                    logger.info("PostgreSQL connection ready (attempt=%d)", attempt)
                    return
                except Exception as exc:
                    last_error = exc
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        logger.error(
                            "PostgreSQL unavailable after %.1fs (%d attempts): %s",
                            timeout,
                            attempt,
                            exc,
                        )
                        raise DatabaseConnectionError(
                            f"PostgreSQL connection failed after {timeout:.1f}s: {exc}"
                        ) from exc
                    sleep_for = min(interval, remaining)
                    logger.warning(
                        "Waiting for PostgreSQL (attempt=%d, retry_in=%.1fs): %s",
                        attempt,
                        sleep_for,
                        exc,
                    )
                    await asyncio.sleep(sleep_for)

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Yield an AsyncSession without automatic commit."""
        async with self._session_factory() as session:
            yield session

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """Yield an AsyncSession wrapped in a commit/rollback transaction."""
        async with self._session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    async def dispose(self) -> None:
        """Close all pooled connections cleanly."""
        with bot_log_context("core", "database"):
            await self._engine.dispose()
            logger.info("PostgreSQL connection pool disposed")
