"""Unit tests for centralized proxy modes, priority, session isolation, masking, and errors."""

from __future__ import annotations

import asyncio
import json
import logging
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp_socks import ProxyConnectionError, ProxyError, ProxyTimeoutError
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from bots.counter_bot import CounterBotSettings, register_counter_bot
from bots.echo_bot import EchoBotSettings, register_echo_bot
from bots.notes_bot import NotesBotSettings, register_notes_bot
from framework.config import (
    AppSettings,
    BotSettingsBase,
    DatabaseSettings,
    LoggingSettings,
    SettingsBundle,
)
from framework.contracts import BotState, InvalidBotConfigError, RestartPolicy
from framework.lifecycle import MultiBotApplication
from framework.logging import setup_logging
from framework.manager import BotManager
from framework.network import (
    ProxyMode,
    ProxyResolver,
    ProxySettings,
    TelegramSessionFactory,
    build_telegram_session,
    mask_proxy_url,
    sanitize_proxy_credentials,
)

TOK_ECHO = "1000001:AAHTestTokenEchoBot123456789012"
TOK_NOTES = "2000002:AAHTestTokenNotesBot12345678901"
TOK_COUNTER = "3000003:AAHTestTokenCounterBot123456789"
TOK_CALENDAR = "4000004:AAHTestTokenCalendarBot12345678"


class _CustomBotSettings(BotSettingsBase):
    model_config = SettingsConfigDict(env_prefix="BOT_CUSTOM_", env_file=None)


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("  http://proxy.example.com:8080  ", "http://proxy.example.com:8080"),
        ("socks4://127.0.0.1:1080", "socks4://127.0.0.1:1080"),
        ("socks5://user:pass@127.0.0.1:1080", "socks5://user:pass@127.0.0.1:1080"),
    ],
)
def test_proxy_settings_url_normalization(raw_value: str | None, expected: str | None) -> None:
    settings = ProxySettings(_env_file=None, telegram_proxy=raw_value)
    assert settings.telegram_proxy == expected


@pytest.mark.parametrize(
    "bad_proxy",
    ["proxy.example.com:8080", "ftp://host:21", "https://host:8443", "http://", "http://host:99999"],
)
def test_proxy_settings_rejects_invalid_url_and_bad_mode(bad_proxy: str) -> None:
    with pytest.raises(ValidationError):
        ProxySettings(_env_file=None, telegram_proxy=bad_proxy)

    with pytest.raises(ValidationError):
        ProxySettings(_env_file=None, telegram_proxy_mode="invalid_mode")  # type: ignore[arg-type]


def test_direct_mode_ignores_all_proxy_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "http://echo.proxy:8080")
    settings = ProxySettings(
        _env_file=None,
        telegram_proxy_mode=ProxyMode.DIRECT,
        telegram_proxy="http://global.proxy:8080",
        per_bot_proxies={"notes_bot": "http://notes.proxy:8080"},
    )
    resolver = ProxyResolver(settings)

    assert resolver.resolve("echo_bot", bot_proxy="http://explicit.proxy:8080") is None
    assert resolver.resolve("notes_bot") is None
    assert resolver.resolve("counter_bot") is None


def test_global_mode_uses_global_proxy_and_ignores_per_bot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "http://echo.proxy:8080")
    settings = ProxySettings(
        _env_file=None,
        telegram_proxy_mode=ProxyMode.GLOBAL,
        telegram_proxy="http://global.proxy:8080",
        per_bot_proxies={"notes_bot": "http://notes.proxy:8080"},
    )
    resolver = ProxyResolver(settings)

    assert resolver.resolve("echo_bot", bot_proxy="http://explicit.proxy:8080") == "http://global.proxy:8080"
    assert resolver.resolve("notes_bot") == "http://global.proxy:8080"
    assert resolver.resolve("counter_bot") == "http://global.proxy:8080"


def test_per_bot_mode_priority_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "http://echo-env.proxy:8080")
    monkeypatch.setenv("NOTES_BOT_PROXY", "http://notes-env.proxy:8080")
    monkeypatch.setenv("CALENDAR_BOT_PROXY", "socks5://calendar-env.proxy:1080")

    settings = ProxySettings(
        _env_file=None,
        telegram_proxy_mode=ProxyMode.PER_BOT,
        telegram_proxy="http://fallback-global.proxy:8080",
        per_bot_proxies={"notes_bot": "http://notes-mapped.proxy:8080"},
    )
    resolver = ProxyResolver(settings)

    # 1. Explicit bot_proxy overrides mapped & env
    assert resolver.resolve("echo_bot", bot_proxy="http://explicit.proxy:8080") == "http://explicit.proxy:8080"
    # 2. per_bot_proxies mapping overrides env
    assert resolver.resolve("notes_bot") == "http://notes-mapped.proxy:8080"
    # 3. <BOT>_PROXY env works for existing & newly added bots without core changes
    assert resolver.resolve("echo_bot") == "http://echo-env.proxy:8080"
    assert resolver.resolve("calendar_bot") == "socks5://calendar-env.proxy:1080"
    # 4. Unconfigured bot falls back to global TELEGRAM_PROXY
    assert resolver.resolve("counter_bot") == "http://fallback-global.proxy:8080"

    # 5. Without global fallback, unconfigured bot goes direct (None)
    resolver_no_fallback = ProxyResolver(
        ProxySettings(
            _env_file=None,
            telegram_proxy_mode=ProxyMode.PER_BOT,
            telegram_proxy=None,
        )
    )
    assert resolver_no_fallback.resolve("counter_bot") is None
    assert resolver_no_fallback.resolve("echo_bot") == "http://echo-env.proxy:8080"


def test_invalid_per_bot_env_proxy_fails_at_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "not_a_valid_proxy")
    resolver = ProxyResolver(
        ProxySettings(_env_file=None, telegram_proxy_mode=ProxyMode.PER_BOT)
    )
    manager = BotManager(proxy_resolver=resolver)
    with pytest.raises(InvalidBotConfigError):
        register_echo_bot(manager, settings=EchoBotSettings(_env_file=None, enabled=True, token=TOK_ECHO))


def test_masking_hides_credentials_in_urls_and_tracebacks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    raw_url = "http://alice:SuperSecret123@proxy.example.com:8080"
    assert mask_proxy_url(raw_url) == "http://***:***@proxy.example.com:8080"
    assert "SuperSecret123" not in sanitize_proxy_credentials(f"Failed via {raw_url}")

    setup_logging(LoggingSettings(_env_file=None, log_level="ERROR", log_format="json"))
    logger = logging.getLogger("tests.proxy.mask")
    try:
        raise RuntimeError(f"Connection failed via {raw_url}")
    except RuntimeError:
        logger.exception("Cannot reach %s", raw_url)

    output = capsys.readouterr().out.strip()
    payload = json.loads(output)
    assert "SuperSecret123" not in output
    assert "alice" not in output
    assert "***:***@" in payload["message"]
    assert "***:***@" in payload["exception"]


async def test_session_factory_and_three_bots_per_bot_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "http://10.10.1.1:8001")
    monkeypatch.setenv("NOTES_BOT_PROXY", "socks4://10.10.1.2:8002")
    # counter_bot falls back to global proxy

    settings = ProxySettings(
        _env_file=None,
        telegram_proxy_mode=ProxyMode.PER_BOT,
        telegram_proxy="socks5://10.10.1.9:1080",
    )
    factory = TelegramSessionFactory(ProxyResolver(settings))
    s_direct = build_telegram_session(None)
    s_echo = factory.create_session("echo_bot")
    try:
        assert s_direct.proxy is None
        assert s_echo.proxy == "http://10.10.1.1:8001"
        assert s_direct is not s_echo
    finally:
        await s_direct.close()
        await s_echo.close()

    created_bots: dict[str, Bot] = {}
    close_spies: list[AsyncMock] = []

    async def mock_polling(dp: Dispatcher, bot: Bot, _timeout: int) -> None:
        name = dp.workflow_data["bot_context"].name
        created_bots[name] = bot
        orig_close = bot.session.close
        spy = AsyncMock(side_effect=orig_close)
        monkeypatch.setattr(bot.session, "close", spy)
        close_spies.append(spy)
        await asyncio.Future()

    manager = BotManager(
        proxy_resolver=ProxyResolver(settings),
        polling_runner=mock_polling,
    )
    register_echo_bot(manager, settings=EchoBotSettings(_env_file=None, enabled=True, token=TOK_ECHO))
    register_notes_bot(manager, settings=NotesBotSettings(_env_file=None, enabled=True, token=TOK_NOTES))
    register_counter_bot(
        manager,
        settings=CounterBotSettings(_env_file=None, enabled=True, token=TOK_COUNTER),
    )
    # New bot registered without core/network modifications, using BotSettingsBase.proxy
    custom_cfg = _CustomBotSettings(
        _env_file=None,
        enabled=True,
        token=TOK_CALENDAR,
        proxy="http://10.10.1.4:8004",
    )
    manager.register(name="calendar_bot", token=custom_cfg.token, router=Router(), config=custom_cfg)

    await manager.start_all()
    try:
        await asyncio.sleep(0.05)
        assert set(created_bots) == {"echo_bot", "notes_bot", "counter_bot", "calendar_bot"}
        sessions = [b.session for b in created_bots.values()]
        assert len({id(s) for s in sessions}) == 4  # never shared across bots
        assert created_bots["echo_bot"].session.proxy == "http://10.10.1.1:8001"
        assert created_bots["notes_bot"].session.proxy == "socks4://10.10.1.2:8002"
        assert created_bots["counter_bot"].session.proxy == "socks5://10.10.1.9:1080"
        assert created_bots["calendar_bot"].session.proxy == "http://10.10.1.4:8004"

        # Restarting echo_bot creates a brand-new session and closes old one without touching others
        old_echo_session = created_bots["echo_bot"].session
        await manager.restart_bot("echo_bot", timeout=2.0)
        await asyncio.sleep(0.05)
        assert created_bots["echo_bot"].session is not old_echo_session
        assert created_bots["echo_bot"].session.proxy == "http://10.10.1.1:8001"
    finally:
        await manager.stop_all(timeout=2.0)

    assert len(close_spies) == 5
    assert all(spy.await_count == 1 for spy in close_spies)


async def test_proxy_error_classification_and_bot_isolation() -> None:
    attempts = {"transient": 0, "fatal": 0}
    recovered = asyncio.Event()

    async def mock_polling(dp: Dispatcher, _bot: Bot, _timeout: int) -> None:
        name = dp.workflow_data["bot_context"].name
        if name == "transient_bot":
            attempts["transient"] += 1
            if attempts["transient"] == 1:
                raise ProxyConnectionError("Connection refused to http://alice:secret@proxy.example.com:8080")
            recovered.set()
        elif name == "fatal_proxy_bot":
            attempts["fatal"] += 1
            raise ProxyError("407 Proxy Authentication Required for http://bob:topsecret@proxy.example.com:8080")
        await asyncio.Future()

    manager = BotManager(
        telegram_proxy="http://alice:secret@proxy.example.com:8080",
        polling_runner=mock_polling,
    )
    manager.register(
        name="transient_bot",
        token=TOK_ECHO,
        router=Router(),
        restart_policy=RestartPolicy(initial_delay=0.02, max_delay=0.05, jitter=0.0),
    )
    manager.register(
        name="fatal_proxy_bot",
        token=TOK_NOTES,
        router=Router(),
        restart_policy=RestartPolicy(initial_delay=0.02, max_delay=0.05, jitter=0.0, max_retries=5),
    )
    manager.register(name="healthy_bot", token=TOK_COUNTER, router=Router())

    await manager.start_all()
    try:
        await asyncio.wait_for(recovered.wait(), timeout=2.0)
        await asyncio.sleep(0.05)

        assert attempts["transient"] == 2
        assert manager.get_status("transient_bot").state == BotState.RUNNING
        assert manager.get_status("transient_bot").restart_count == 1

        # ProxyError (auth/protocol) must fail immediately without spin-retrying, and credentials masked
        fatal_status = manager.get_status("fatal_proxy_bot")
        assert attempts["fatal"] == 1
        assert fatal_status.state == BotState.FAILED
        assert "topsecret" not in (fatal_status.last_error or "")
        assert "***:***@" in (fatal_status.last_error or "")

        assert manager.get_status("healthy_bot").state == BotState.RUNNING
    finally:
        await manager.stop_all(timeout=2.0)


async def test_proxy_timeout_error_triggers_retry() -> None:
    attempts = 0
    recovered = asyncio.Event()

    async def mock_polling(_dp: Dispatcher, _bot: Bot, _timeout: int) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProxyTimeoutError("Proxy handshake timed out")
        recovered.set()
        await asyncio.Future()

    manager = BotManager(polling_runner=mock_polling)
    manager.register(
        name="echo_bot",
        token=TOK_ECHO,
        router=Router(),
        restart_policy=RestartPolicy(initial_delay=0.02, max_delay=0.05, jitter=0.0),
    )
    await manager.start_all()
    try:
        await asyncio.wait_for(recovered.wait(), timeout=2.0)
        assert attempts == 2
        assert manager.get_status("echo_bot").state == BotState.RUNNING
    finally:
        await manager.stop_all(timeout=2.0)


async def test_application_wires_proxy_bundle_to_all_bots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_bots: dict[str, Bot] = {}

    async def fake_polling(dp: Dispatcher, bot: Bot, _timeout: int) -> None:
        observed_bots[dp.workflow_data["bot_context"].name] = bot
        await asyncio.Future()

    monkeypatch.setattr("framework.manager.supervisor._default_polling_runner", fake_polling)

    bundle = SettingsBundle(
        app=AppSettings(_env_file=None, app_name="proxy-app", app_env="test", shutdown_timeout=2.0),
        database=DatabaseSettings(_env_file=None, postgres_password="secret"),
        logging=LoggingSettings(_env_file=None, log_level="WARNING", log_format="console"),
        proxy=ProxySettings(
            _env_file=None,
            telegram_proxy_mode=ProxyMode.GLOBAL,
            telegram_proxy="http://proxy.example.com:8080",
        ),
    )

    def _register(mgr: BotManager) -> None:
        mgr.register(name="bot_a", token=TOK_ECHO, router=Router())
        mgr.register(name="bot_b", token=TOK_NOTES, router=Router())

    app = MultiBotApplication(
        settings=bundle,
        register_bots=_register,
        enable_database=False,
        enable_scheduler=False,
    )

    run_task = asyncio.create_task(app.run())
    await asyncio.sleep(0.05)
    assert set(observed_bots) == {"bot_a", "bot_b"}
    assert observed_bots["bot_a"].session is not observed_bots["bot_b"].session
    assert observed_bots["bot_a"].session.proxy == "http://proxy.example.com:8080"
    assert observed_bots["bot_b"].session.proxy == "http://proxy.example.com:8080"

    app.request_stop()
    await asyncio.wait_for(run_task, timeout=2.0)


def test_proxy_settings_respects_env_file_none_and_custom_env_file(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default_env = tmp_path / ".env"
    default_env.write_text(
        "TELEGRAM_PROXY_MODE=per_bot\n"
        "TELEGRAM_PROXY=http://default.proxy:8080\n"
        "ECHO_BOT_PROXY=http://default-echo.proxy:8080\n",
        encoding="utf-8",
    )
    alt_env = tmp_path / "other.env"
    alt_env.write_text(
        "TELEGRAM_PROXY_MODE=per_bot\n"
        "TELEGRAM_PROXY=http://alt-global.proxy:8080\n"
        "ECHO_BOT_PROXY=socks5://alt-echo.proxy:1080\n"
        "CALENDAR_BOT_PROXY=http://alt-cal.proxy:3128\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TELEGRAM_PROXY_MODE", raising=False)
    monkeypatch.delenv("TELEGRAM_PROXY", raising=False)
    monkeypatch.delenv("ECHO_BOT_PROXY", raising=False)
    monkeypatch.delenv("CALENDAR_BOT_PROXY", raising=False)

    # _env_file=None must NOT read .env from cwd
    isolated = ProxySettings(_env_file=None)
    assert isolated.telegram_proxy_mode == ProxyMode.GLOBAL
    assert isolated.telegram_proxy is None
    assert isolated.get_env_proxy("echo_bot") is None

    # _env_file="other.env" must read ONLY other.env (including dynamic <BOT>_PROXY)
    from_alt = ProxySettings(_env_file=alt_env)
    resolver = ProxyResolver(from_alt)
    assert from_alt.telegram_proxy_mode == ProxyMode.PER_BOT
    assert resolver.resolve("echo_bot") == "socks5://alt-echo.proxy:1080"
    assert resolver.resolve("calendar_bot") == "http://alt-cal.proxy:3128"
    assert resolver.resolve("notes_bot") == "http://alt-global.proxy:8080"


def test_per_bot_proxies_key_normalization_and_full_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ECHO_BOT_PROXY", "http://echo-env.proxy:8080")
    settings = ProxySettings(
        _env_file=None,
        telegram_proxy_mode=ProxyMode.PER_BOT,
        telegram_proxy="http://global.proxy:8080",
        per_bot_proxies={" Echo-Bot ": "http://mapped-echo.proxy:8080"},
    )
    resolver = ProxyResolver(settings)

    # BotSettingsBase.proxy > per_bot_proxies > <BOT>_PROXY > TELEGRAM_PROXY
    bot_cfg = _CustomBotSettings(
        _env_file=None,
        enabled=True,
        token=TOK_ECHO,
        proxy="http://cfg-echo.proxy:8080",
    )
    assert resolver.resolve("echo_bot", bot_proxy="http://def-echo.proxy:8080") == "http://def-echo.proxy:8080"
    assert resolver.resolve("echo_bot", bot_proxy=bot_cfg.proxy) == "http://cfg-echo.proxy:8080"
    assert resolver.resolve("echo_bot") == "http://mapped-echo.proxy:8080"
    assert resolver.resolve("echo-bot") == "http://mapped-echo.proxy:8080"
    assert resolver.resolve("ECHO_BOT") == "http://mapped-echo.proxy:8080"


def test_validation_error_hides_proxy_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_url = "https://alice:TopSecret999@proxy.example.com:8443"
    bad_port_url = "http://bob:TopSecret999@proxy.example.com:badport"

    with pytest.raises(ValidationError) as exc_global:
        ProxySettings(_env_file=None, telegram_proxy=secret_url)
    assert "TopSecret999" not in str(exc_global.value)
    assert "alice" not in str(exc_global.value)
    assert "telegram_proxy" in str(exc_global.value)

    with pytest.raises(ValidationError) as exc_bot_cfg:
        _CustomBotSettings(_env_file=None, enabled=True, token=TOK_ECHO, proxy=bad_port_url)
    assert "TopSecret999" not in str(exc_bot_cfg.value)
    assert "bob" not in str(exc_bot_cfg.value)

    monkeypatch.setenv("ECHO_BOT_PROXY", secret_url)
    manager = BotManager(
        proxy_resolver=ProxyResolver(
            ProxySettings(_env_file=None, telegram_proxy_mode=ProxyMode.PER_BOT)
        )
    )
    with pytest.raises(InvalidBotConfigError) as exc_dyn:
        register_echo_bot(manager, settings=EchoBotSettings(_env_file=None, enabled=True, token=TOK_ECHO))
    assert "TopSecret999" not in str(exc_dyn.value)
    assert "alice" not in str(exc_dyn.value)


async def test_bot_constructor_failure_closes_session_without_leaks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed_sessions: list[bool] = []
    created_sessions: list[AiohttpSession] = []

    def _track_create_session(self: TelegramSessionFactory, bot_name: str, *, bot_proxy: str | None = None):
        sess = AiohttpSession(proxy=self.resolve_proxy(bot_name, bot_proxy=bot_proxy))
        orig_close = sess.close

        async def _spy_close() -> None:
            closed_sessions.append(True)
            await orig_close()

        monkeypatch.setattr(sess, "close", _spy_close)
        created_sessions.append(sess)
        return sess

    monkeypatch.setattr(TelegramSessionFactory, "create_session", _track_create_session)

    def _broken_bot(*_args: object, **_kwargs: object) -> Bot:
        raise ValueError("Simulated Bot constructor failure")

    monkeypatch.setattr("framework.manager.supervisor.Bot", _broken_bot)

    manager = BotManager(telegram_proxy="http://proxy.example.com:8080")
    manager.register(name="echo_bot", token=TOK_ECHO, router=Router())

    await manager.start_all()
    await asyncio.sleep(0.05)

    assert manager.get_status("echo_bot").state == BotState.FAILED
    assert len(created_sessions) == 1
    assert closed_sessions == [True]
    await manager.stop_all(timeout=2.0)


def test_stack_info_sanitizes_proxy_credentials(capsys: pytest.CaptureFixture[str]) -> None:
    secret_url = "http://carol:StackSecret42@proxy.example.com:8080"

    def _emit_with_stack(url: str) -> None:
        _ = url
        logging.getLogger("tests.stack").error("Error using %s", url, stack_info=True)

    setup_logging(LoggingSettings(_env_file=None, log_level="ERROR", log_format="console"))
    _emit_with_stack(secret_url)
    console_out = capsys.readouterr().out
    assert "StackSecret42" not in console_out
    assert "carol" not in console_out
    assert "***:***@" in console_out

    setup_logging(LoggingSettings(_env_file=None, log_level="ERROR", log_format="json"))
    _emit_with_stack(secret_url)
    json_out = capsys.readouterr().out.strip()
    payload = json.loads(json_out)
    assert "StackSecret42" not in json_out
    assert "carol" not in json_out
    assert "stack_info" in payload


async def test_legacy_constructors_and_app_settings_deprecation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed_bots: list[Bot] = []

    async def fake_polling(_dp: Dispatcher, bot: Bot, _timeout: int) -> None:
        observed_bots.append(bot)
        await asyncio.Future()

    monkeypatch.setattr("framework.manager.supervisor._default_polling_runner", fake_polling)

    with pytest.warns(DeprecationWarning, match="AppSettings\\(telegram_proxy=...\\) is deprecated"):
        legacy_app = AppSettings(
            _env_file=None,
            app_name="legacy",
            app_env="test",
            shutdown_timeout=2.0,
            telegram_proxy="http://proxy.example.com:8080",
        )

    # 3-argument SettingsBundle preserves legacy AppSettings(telegram_proxy=...)
    bundle = SettingsBundle(
        app=legacy_app,
        database=DatabaseSettings(_env_file=None, postgres_password="secret"),
        logging=LoggingSettings(_env_file=None, log_level="WARNING", log_format="console"),
    )
    assert bundle.proxy is not None
    assert bundle.proxy.telegram_proxy == "http://proxy.example.com:8080"

    app = MultiBotApplication(
        settings=bundle,
        register_bots=lambda mgr: mgr.register(name="legacy_bot", token=TOK_ECHO, router=Router()),
        enable_database=False,
        enable_scheduler=False,
    )
    run_task = asyncio.create_task(app.run())
    await asyncio.sleep(0.05)
    assert len(observed_bots) == 1
    assert observed_bots[0].session.proxy == "http://proxy.example.com:8080"
    app.request_stop()
    await asyncio.wait_for(run_task, timeout=2.0)
