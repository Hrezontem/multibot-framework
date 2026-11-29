"""Bot modules package and Alembic model autodiscovery."""

from __future__ import annotations

import importlib
import pkgutil
from pathlib import Path


def discover_bot_models() -> None:
    """Import ``models`` modules inside every bot package under ``bots/``."""
    package_dir = Path(__file__).resolve().parent
    for module_info in pkgutil.iter_modules([str(package_dir)]):
        if not module_info.ispkg:
            continue
        models_module = f"bots.{module_info.name}.models"
        try:
            importlib.import_module(models_module)
        except ModuleNotFoundError as exc:
            if exc.name != models_module:
                raise
