"""Notes Bot package."""

from bots.notes_bot.config import NotesBotSettings
from bots.notes_bot.models import NoteItem
from bots.notes_bot.router import create_notes_router, register_notes_bot

__all__ = ["NoteItem", "NotesBotSettings", "create_notes_router", "register_notes_bot"]
