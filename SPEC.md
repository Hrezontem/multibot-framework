# SPEC.md — Техническая спецификация MultiBot Framework

## 1. Технологический стек и версии

- **Язык**: Python `>=3.12` (в контейнере: `python:3.12-slim`).
- **Telegram API**: `aiogram >=3.13,<4.0`.
- **БД и ORM**: PostgreSQL 16+, `SQLAlchemy >=2.0`, `asyncpg >=0.29`, `alembic >=1.13`.
- **Конфигурация**: `pydantic >=2.7`, `pydantic-settings >=2.2`.
- **Тестирование**: `pytest`, `pytest-asyncio`.
- **Контейнеризация**: Docker / Docker Compose (`Dockerfile`, `compose.yaml`), совместимость с OCI/Podman.

---

## 2. Публичный API ядра (`framework`)

### 2.1. Контракты и регистрация бота

```python
@dataclass(slots=True)
class RestartPolicy:
    enabled: bool = True
    initial_delay: float = 2.0
    max_delay: float = 60.0
    backoff_factor: float = 2.0
    jitter: float = 0.2
    max_retries: int | None = None

@dataclass(slots=True)
class BackgroundTaskSpec:
    name: str
    coro_factory: Callable[[BotContext], Coroutine[Any, Any, None]]
    interval_seconds: float | None = None
    restart_on_error: bool = True
    restart_delay: float = 5.0

@dataclass(slots=True)
class BotDefinition:
    name: str
    token: SecretStr | str
    router: Router
    enabled: bool = True
    config: BaseModel | None = None
    dependencies: dict[str, Any] | Callable[[BotContext], dict[str, Any]] | None = None
    middlewares: Sequence[BaseMiddleware] = ()
    error_handlers: Sequence[tuple[Any, Callable[..., Awaitable[Any]]]] = ()
    storage: BaseStorage | None = None
    default_properties: DefaultBotProperties | None = None
    restart_policy: RestartPolicy = field(default_factory=RestartPolicy)
    background_tasks: Sequence[BackgroundTaskSpec] = ()
    inject_db_session: bool = True
    polling_timeout: int = 30
```

Регистрация:
```python
manager.register(
    name="example_bot",
    token=bot_settings.token,
    router=example_router,
    enabled=bot_settings.enabled,
    config=bot_settings,
    dependencies={...},
    middlewares=[...],
    background_tasks=[...],
)
```
Альтернативно: `manager.register_definition(definition: BotDefinition)`.

**Правила валидации при регистрации**:
- `name`: соответствует `^[a-z][a-z0-9_-]*$`, уникально в `BotManager` (`DuplicateBotNameError` / `InvalidBotConfigError`).
- `token`: непустой токен (формат `<digits>:<secret>` или `SecretStr`), уникален по SHA-256 хэшу (`DuplicateBotTokenError`), если `enabled=True`. При `enabled=False` токен может быть пустым/опциональным, чтобы отключённый бот не требовал боевого токена.
- `router`: экземпляр `aiogram.Router` без привязанного `parent_router`.

### 2.2. Управление жизненным циклом (`BotManager`)

- `register(...) -> None` / `register_definition(definition: BotDefinition) -> None`
- `start_all() -> None`
- `stop_all(timeout: float = 15.0) -> None`
- `start_bot(name: str) -> None`
- `stop_bot(name: str, timeout: float = 10.0) -> None`
- `restart_bot(name: str, timeout: float = 10.0) -> None`
- `get_status(name: str) -> BotStatus` / `list_statuses() -> dict[str, BotStatus]`

### 2.3. `MultiBotApplication` (`framework/lifecycle/`)

1. Инициализирует логирование (`setup_logging`).
2. Инициализирует `DatabaseManager` и ожидает готовности PostgreSQL (`wait_for_db`).
3. Подключает опциональный `SchedulerManager`.
4. Запускает `BotManager.start_all()`.
5. Обрабатывает `SIGINT`/`SIGTERM` и выполняет `shutdown` (`BotManager.stop_all()` → `SchedulerManager.stop_all()` → `DatabaseManager.dispose()`).

---

## 3. Конфигурация (`framework/config/`)

- `AppSettings`: `APP_NAME`, `APP_ENV`, `SHUTDOWN_TIMEOUT`, `DB_WAIT_TIMEOUT`, `DB_WAIT_INTERVAL`.
- `DatabaseSettings`: `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD: SecretStr`, `POSTGRES_DB`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_ECHO`, вычисляемое свойство `async_dsn` (`postgresql+asyncpg://...`).
- `LoggingSettings`: `LOG_LEVEL`, `LOG_FORMAT` (`console` | `json`), `LOG_BOT_FILTER` (CSV имён ботов).
- `BotSettingsBase`: `enabled: bool = True`, `token: SecretStr | None = None` с валидатором (при `enabled=True` токен обязателен и непустой).

---

## 4. Database Manager (`framework/database/`)

- `DatabaseManager(settings: DatabaseSettings)`:
  - `engine: AsyncEngine`, `session_factory: async_sessionmaker[AsyncSession]`
  - `check_connection() -> None` (`SELECT 1`)
  - `wait_for_db(timeout: float, interval: float) -> None`
  - `session() -> AsyncIterator[AsyncSession]`
  - `transaction() -> AsyncIterator[AsyncSession]`
  - `dispose() -> None`
- `Base(DeclarativeBase)` с `MetaData(naming_convention=...)`.
- Хелпер `bot_table_name(bot_name: str, table_name: str) -> str` для формирования имён таблиц вида `<bot_name>_<table_name>`.
- `DbSessionMiddleware(BaseMiddleware)`: инъекция `session` и `db` в обработчики с транзакцией на время апдейта.
- Alembic (`migrations/env.py`): async-режим, единая таблица `alembic_version`, импорт метаданных всех моделей ботов.

---

## 5. Логирование (`framework/logging/`)

- `bot_name_var: ContextVar[str]` (default `"core"`), `component_var: ContextVar[str]` (default `"app"`).
- Поля: `timestamp`, `level`, `bot`, `component`, `logger`, `message`, `exc_info`.
- `BotLogFilter`: фильтрация по `LOG_BOT_FILTER`.

---

## 6. Фоновые задачи (`framework/scheduler/`)

- `SchedulerManager`: `register_task`, `start_owner_tasks`, `stop_owner_tasks`, `start_all`, `stop_all`.
- Изолированные `asyncio.Task` с контекстом бота (`bot_name_var`, `component_var`), поддержкой интервального и долгоживущего режимов, рестартом при ошибке (`restart_on_error`) и отменой по таймауту.

---

## 7. Контейнеризация (Docker / Compose)

- **`Dockerfile`**: `python:3.12-slim`, non-root `appuser`, `requirements.txt`, `STOPSIGNAL SIGTERM`, `CMD ["python", "-u", "main.py"]`.
- **`compose.yaml`**:
  - `postgres` (`postgres:16-alpine`), named volume `pgdata`, `healthcheck` (`pg_isready`), `restart: unless-stopped`, сеть `multibot_net`.
  - `app` (`build: .`), `env_file: .env`, `depends_on: postgres: condition: service_healthy`, `restart: unless-stopped`, сеть `multibot_net`.

---

## 8. Критерии приёмки

1. `main.py` запускает >= 2 ботов одновременно в одном `asyncio` event loop.
2. Падение одного бота не останавливает остальные.
3. `restart_bot(name)` перезапускает целевой бот изолированно.
4. Дубликаты `name` и `token` отклоняются при регистрации.
5. `SIGTERM`/`SIGINT` корректно останавливает ботов, фоновые задачи и пул БД.
6. Все unit и PostgreSQL integration тесты проходят в `pytest`.
7. Добавление нового бота не требует правок в `framework/`.
8. Сборка и запуск работают в контейнере, `example_bot` отвечает на `/start` и работает с PostgreSQL.
