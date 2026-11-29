"""Background tasks for Example Bot."""

from __future__ import annotations

from bots.example_bot.services import ExampleUserService
from framework import BackgroundTaskSpec, BotContext


async def log_user_stats(ctx: BotContext | None) -> None:
    """Periodic background task querying PostgreSQL via BotContext.db."""
    if ctx is None or ctx.db is None:
        return
    service = ExampleUserService()
    async with ctx.db.session() as session:
        total = await service.count_users(session)
    if ctx.logger is not None:
        ctx.logger.info("Example Bot periodic stats: total_users=%d", total)


def build_background_tasks(interval_seconds: float) -> list[BackgroundTaskSpec]:
    """Build Example Bot background task specs."""
    return [
        BackgroundTaskSpec(
            name="stats_heartbeat",
            coro_factory=log_user_stats,
            interval_seconds=interval_seconds,
            restart_on_error=True,
            restart_delay=10.0,
        )
    ]
