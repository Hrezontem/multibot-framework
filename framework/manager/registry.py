"""Bot registration validation and registry."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator

from aiogram import Router
from aiogram.utils.token import TokenValidationError, validate_token
from pydantic import SecretStr

from framework.contracts.exceptions import (
    BotNotFoundError,
    BotRouterConflictError,
    DuplicateBotNameError,
    DuplicateBotTokenError,
    InvalidBotConfigError,
)
from framework.contracts.models import BotDefinition

_BOT_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")


def extract_token(token: SecretStr | str | None) -> str:
    """Extract raw stripped token string without exposing it in exceptions."""
    if token is None:
        return ""
    if isinstance(token, SecretStr):
        return token.get_secret_value().strip()
    return str(token).strip()


def hash_token(raw_token: str) -> str:
    """Return a deterministic SHA-256 digest of a bot token for uniqueness checks."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class BotRegistry:
    """Stores validated bot definitions and enforces name/token/router uniqueness."""

    def __init__(self) -> None:
        self._definitions: dict[str, BotDefinition] = {}
        self._token_hashes: dict[str, str] = {}
        self._router_ids: dict[int, str] = {}

    def register(self, definition: BotDefinition) -> None:
        """Validate and store a ``BotDefinition``."""
        if not definition.name or not _BOT_NAME_RE.match(definition.name):
            raise InvalidBotConfigError(
                f"Invalid bot name {definition.name!r}: must match {_BOT_NAME_RE.pattern}"
            )
        if definition.name in self._definitions:
            raise DuplicateBotNameError(f"Bot {definition.name!r} is already registered")

        if not isinstance(definition.router, Router):
            raise BotRouterConflictError(
                f"Bot {definition.name!r} router must be an aiogram.Router instance"
            )
        if definition.router.parent_router is not None:
            raise BotRouterConflictError(
                f"Router for bot {definition.name!r} is already attached to another parent router"
            )
        router_id = id(definition.router)
        if router_id in self._router_ids:
            owner = self._router_ids[router_id]
            raise BotRouterConflictError(
                f"Router for bot {definition.name!r} is already used by bot {owner!r}"
            )

        raw_token = extract_token(definition.token)
        if definition.enabled:
            if not raw_token:
                raise InvalidBotConfigError(
                    f"Bot {definition.name!r} is enabled but has an empty token"
                )
            try:
                validate_token(raw_token)
            except TokenValidationError as exc:
                raise InvalidBotConfigError(
                    f"Bot {definition.name!r} has an invalid Telegram bot token format"
                ) from exc

        if raw_token:
            digest = hash_token(raw_token)
            if digest in self._token_hashes:
                existing = self._token_hashes[digest]
                raise DuplicateBotTokenError(
                    f"Bot {definition.name!r} token duplicates already registered bot {existing!r}"
                )
            self._token_hashes[digest] = definition.name

        self._router_ids[router_id] = definition.name
        self._definitions[definition.name] = definition

    def get(self, name: str) -> BotDefinition:
        """Return a registered ``BotDefinition`` or raise ``BotNotFoundError``."""
        try:
            return self._definitions[name]
        except KeyError as exc:
            raise BotNotFoundError(f"Bot {name!r} is not registered") from exc

    def __contains__(self, name: str) -> bool:
        return name in self._definitions

    def __len__(self) -> int:
        return len(self._definitions)

    def __iter__(self) -> Iterator[BotDefinition]:
        return iter(self._definitions.values())
