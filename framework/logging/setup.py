"""Logging configuration, formatters, and bot-level filters."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from framework.config.settings import LoggingSettings
from framework.logging.context import bot_name_var, component_var
from framework.network.proxy import sanitize_proxy_credentials


class BotContextFilter(logging.Filter):
    """Attach ``bot_name`` and ``component`` fields from ContextVars onto LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "bot_name"):
            record.bot_name = bot_name_var.get()
        if not hasattr(record, "component"):
            record.component = component_var.get()
        return True


class BotNameAllowFilter(logging.Filter):
    """Allow only log records belonging to configured bot names."""

    def __init__(self, allowed_bots: set[str]) -> None:
        super().__init__()
        self._allowed_bots = set(allowed_bots)

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._allowed_bots:
            return True
        bot_name = getattr(record, "bot_name", bot_name_var.get())
        return bot_name in self._allowed_bots


class ConsoleFormatter(logging.Formatter):
    """Human-readable structured formatter for local development."""

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        bot_name = getattr(record, "bot_name", "core")
        component = getattr(record, "component", "app")
        message = sanitize_proxy_credentials(record.getMessage())
        line = (
            f"{timestamp} | {record.levelname:<8} | "
            f"bot={bot_name} | comp={component} | {record.name} | {message}"
        )
        if record.exc_info:
            line = f"{line}\n{sanitize_proxy_credentials(self.formatException(record.exc_info))}"
        if record.stack_info:
            line = f"{line}\n{sanitize_proxy_credentials(self.formatStack(record.stack_info))}"
        return line


class JsonFormatter(logging.Formatter):
    """Single-line JSON formatter for container log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, str] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "bot": getattr(record, "bot_name", "core"),
            "component": getattr(record, "component", "app"),
            "logger": record.name,
            "message": sanitize_proxy_credentials(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = sanitize_proxy_credentials(
                self.formatException(record.exc_info)
            )
        if record.stack_info:
            payload["stack_info"] = sanitize_proxy_credentials(
                self.formatStack(record.stack_info)
            )
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(settings: LoggingSettings) -> None:
    """Configure root logger with ContextVar attribution, formatters, and filters."""
    handler = logging.StreamHandler(stream=sys.stdout)
    handler.addFilter(BotContextFilter())
    if settings.bot_filter_set:
        handler.addFilter(BotNameAllowFilter(settings.bot_filter_set))

    formatter: logging.Formatter = (
        JsonFormatter() if settings.log_format == "json" else ConsoleFormatter()
    )
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(settings.log_level)
    root.addHandler(handler)


def get_bot_logger(bot_name: str, component: str = "bot") -> logging.LoggerAdapter[logging.Logger]:
    """Return a LoggerAdapter tagged with explicit bot name and component."""
    logger = logging.getLogger(f"bots.{bot_name}.{component}")
    return logging.LoggerAdapter(logger, {"bot_name": bot_name, "component": component})
