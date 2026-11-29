"""SQLAlchemy DeclarativeBase and table naming helpers."""

from __future__ import annotations

import re

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class Base(DeclarativeBase):
    """Shared SQLAlchemy ORM base for all bot models."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def bot_table_name(bot_name: str, table_name: str) -> str:
    """Build a prefixed PostgreSQL table name ``<bot_name>_<table_name>``."""
    normalized_bot = bot_name.replace("-", "_")
    if not _IDENTIFIER_RE.match(normalized_bot):
        raise ValueError(f"Invalid bot name for table prefix: {bot_name!r}")
    if not _IDENTIFIER_RE.match(table_name):
        raise ValueError(f"Invalid table name: {table_name!r}")
    return f"{normalized_bot}_{table_name}"
