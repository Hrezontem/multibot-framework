"""Business services for Example Bot."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bots.example_bot.models import ExampleUser


class ExampleUserService:
    """Encapsulates persistence logic for Example Bot users."""

    async def record_start(
        self,
        session: AsyncSession,
        *,
        telegram_id: int,
        username: str | None,
        first_name: str | None,
    ) -> ExampleUser:
        """Create or update a user record and increment ``starts_count``."""
        stmt = select(ExampleUser).where(ExampleUser.telegram_id == telegram_id)
        user = await session.scalar(stmt)
        if user is None:
            user = ExampleUser(
                telegram_id=telegram_id,
                username=username,
                first_name=first_name,
                starts_count=1,
            )
            session.add(user)
            await session.flush()
            return user

        user.username = username
        user.first_name = first_name
        user.starts_count += 1
        await session.flush()
        return user

    async def count_users(self, session: AsyncSession) -> int:
        """Return total number of recorded users for Example Bot."""
        stmt = select(func.count()).select_from(ExampleUser)
        return int(await session.scalar(stmt) or 0)
