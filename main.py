"""Single-process entrypoint for MultiBot Framework."""

from __future__ import annotations

import asyncio

from bots.registry import register_bots
from framework import MultiBotApplication


def main() -> None:
    """Initialize and run MultiBotApplication in a single asyncio event loop."""
    app = MultiBotApplication(register_bots=register_bots)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
