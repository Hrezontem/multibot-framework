"""Integration tests against a live PostgreSQL instance."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import Integer, String, select, text
from sqlalchemy.orm import Mapped, mapped_column

from framework.config import DatabaseSettings
from framework.database import Base, DatabaseManager, DbSessionMiddleware, bot_table_name

pytestmark = pytest.mark.integration


class _IntegrationItem(Base):
    __tablename__ = bot_table_name("inttest", "items")

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)


def _live_db_settings() -> DatabaseSettings:
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    if host == "localhost":
        host = "127.0.0.1"
    return DatabaseSettings(postgres_host=host)


async def test_postgres_crud_commit_rollback_and_dispose() -> None:
    db = DatabaseManager(_live_db_settings())
    try:
        await db.wait_for_db(timeout=10.0, interval=1.0)
        await db.check_connection()

        async with db.engine.begin() as conn:
            await conn.run_sync(_IntegrationItem.__table__.drop, checkfirst=True)
            await conn.run_sync(_IntegrationItem.__table__.create)

        async with db.transaction() as session:
            session.add(_IntegrationItem(name="persisted"))

        with pytest.raises(RuntimeError):
            async with db.transaction() as session:
                session.add(_IntegrationItem(name="rolled_back"))
                raise RuntimeError("trigger rollback")

        async with db.session() as session:
            names = list((await session.scalars(select(_IntegrationItem.name))).all())
            assert names == ["persisted"]

        async with db.engine.begin() as conn:
            await conn.run_sync(_IntegrationItem.__table__.drop, checkfirst=True)
    finally:
        await db.dispose()
        assert db.engine.pool.checkedout() == 0


async def test_db_session_middleware_with_real_postgres() -> None:
    db = DatabaseManager(_live_db_settings())
    middleware = DbSessionMiddleware(db)
    try:
        await db.wait_for_db(timeout=10.0, interval=1.0)
        async with db.engine.begin() as conn:
            await conn.run_sync(_IntegrationItem.__table__.drop, checkfirst=True)
            await conn.run_sync(_IntegrationItem.__table__.create)

        async def ok_handler(_event: object, data: dict[str, object]) -> str:
            session = data["session"]
            assert data["db"] is db
            session.add(_IntegrationItem(name="mw_ok"))  # type: ignore[attr-defined]
            return "done"

        async def fail_handler(_event: object, data: dict[str, object]) -> None:
            session = data["session"]
            session.add(_IntegrationItem(name="mw_fail"))  # type: ignore[attr-defined]
            raise ValueError("handler error")

        assert await middleware(ok_handler, object(), {}) == "done"
        with pytest.raises(ValueError):
            await middleware(fail_handler, object(), {})

        async with db.session() as session:
            names = list((await session.scalars(select(_IntegrationItem.name))).all())
            assert names == ["mw_ok"]

        async with db.engine.begin() as conn:
            await conn.run_sync(_IntegrationItem.__table__.drop, checkfirst=True)
    finally:
        await db.dispose()
        assert db.engine.pool.checkedout() == 0


async def test_alembic_upgrade_and_downgrade_against_postgres() -> None:
    project_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["POSTGRES_HOST"] = _live_db_settings().postgres_host
    db = DatabaseManager(_live_db_settings())
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=project_root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        async with db.session() as session:
            reg = (
                await session.execute(text("SELECT to_regclass('example_bot_users')"))
            ).scalar_one()
            assert reg == "example_bot_users"

        subprocess.run(
            [sys.executable, "-m", "alembic", "downgrade", "base"],
            cwd=project_root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        async with db.session() as session:
            reg = (
                await session.execute(text("SELECT to_regclass('example_bot_users')"))
            ).scalar_one()
            assert reg is None
    finally:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=project_root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        await db.dispose()
