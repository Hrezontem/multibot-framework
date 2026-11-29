"""Example Bot package."""

from bots.example_bot.config import ExampleBotSettings
from bots.example_bot.models import ExampleUser
from bots.example_bot.router import create_example_router, register_example_bot

__all__ = [
    "ExampleBotSettings",
    "ExampleUser",
    "create_example_router",
    "register_example_bot",
]
