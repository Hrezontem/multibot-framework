"""SQLAlchemy models for Echo Bot."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from framework import Base, bot_table_name


class EchoStat(Base):
    """Per-user message counter and last echoed text for Echo Bot."""

    __tablename__ = bot_table_name("echo_bot", "stats")

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True, nullable=False)
    messages_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_text: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        nullable=False,
    )
