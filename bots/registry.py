"""Central bot registration entrypoint.

New bots are connected here without modifying core ``framework`` modules.
"""

from __future__ import annotations

from bots.counter_bot import register_counter_bot
from bots.echo_bot import register_echo_bot
from bots.example_bot import register_example_bot
from bots.notes_bot import register_notes_bot
from framework import BotManager


def register_bots(manager: BotManager) -> None:
    """Register all application bots into the provided BotManager."""
    register_example_bot(manager)
    register_echo_bot(manager)
    register_notes_bot(manager)
    register_counter_bot(manager)
