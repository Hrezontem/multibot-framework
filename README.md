# MultiBot Framework для Telegram

Внутренняя модульная Python-библиотека и шаблон инфраструктуры для одновременного запуска и управления несколькими независимыми Telegram-ботами (`aiogram 3.x`) в одном Python-процессе (`asyncio`), одном контейнере приложения и с общей базой данных PostgreSQL.

Подробные проектные документы: [ARCHITECTURE.md](ARCHITECTURE.md) и [SPEC.md](SPEC.md).

---

## 1. Назначение и возможности

- **Мультиботность в одном процессе**: запуск произвольного числа ботов через единый `main.py` и общий `asyncio` event loop.
- **Изоляция ботов**: каждый бот получает собственные `aiogram.Bot`, `Dispatcher`, `FSMStorage`, `Router`, конфигурацию, middleware и error handlers.
- **Изоляция отказов**: падение или сетевой сбой одного бота не останавливает остальные боты и не обрушивает приложение.
- **Контролируемый перезапуск и backoff**: экспоненциальный backoff с jitter для временных сетевых сбоев; мгновенный переход в `FAILED` без бесконечных повторов при фатальных ошибках (`TelegramUnauthorizedError`); точечный `restart_bot(name)`.
- **Защита от конфликтов polling**: проверка уникальности `name`, SHA-256 токена и непривязанности `Router` на этапе регистрации.
- **Общая инфраструктура PostgreSQL**: единый `AsyncEngine` (`SQLAlchemy 2.x + asyncpg`), пул соединений, `DatabaseManager`, `DbSessionMiddleware`, поддержка `Alembic` и логическое разделение таблиц префиксами (`<bot_name>_<table>`).
- **Централизованное логирование**: автоматический проброс `bot` и `component` через `contextvars`, форматы `console` и `json`, фильтрация по имени бота (`LOG_BOT_FILTER`).
- **Необязательный планировщик фоновых задач**: `SchedulerManager` на чистом `asyncio` для app-level и bot-level задач с изоляцией ошибок и отменой по таймауту.
- **Подключение новых ботов без правки ядра**: пакет `framework/` полностью отделён от `bots/`.

---

## 2. Архитектура и основные компоненты

```text
main.py
 └── MultiBotApplication (framework/lifecycle)
      ├── ConfigManager      (framework/config)     — Pydantic Settings + валидация
      ├── LoggingSystem      (framework/logging)    — ContextVar, JSON/Console, фильтры
      ├── DatabaseManager    (framework/database)   — AsyncEngine, pool, session/transaction
      ├── SchedulerManager   (framework/scheduler)  — изолированные фоновые задачи
      └── BotManager         (framework/manager)    — BotRegistry + BotSupervisor на каждый бот
           └── bots/registry.py                     — регистрация ботов через публичный API
```

| Модуль | Назначение |
|---|---|
| `framework/contracts/` | `BotDefinition`, `BotContext`, `BotState`, `BotStatus`, `RestartPolicy`, `BackgroundTaskSpec`, `BotRegistrar`, исключения ядра |
| `framework/config/` | `AppSettings`, `DatabaseSettings`, `LoggingSettings`, `BotSettingsBase`, `SettingsBundle`, `load_settings()` |
| `framework/logging/` | `setup_logging()`, `get_bot_logger()`, `bot_log_context()`, `ConsoleFormatter`, `JsonFormatter`, `BotNameAllowFilter` |
| `framework/database/` | `DatabaseManager`, `Base`, `bot_table_name()`, `DbSessionMiddleware`, `DatabaseConnectionError` |
| `framework/manager/` | `BotManager`, `BotRegistry`, `BotSupervisor`, `LoggingContextMiddleware` |
| `framework/scheduler/` | `SchedulerManager`, `SchedulerError` |
| `framework/lifecycle/` | `MultiBotApplication` (инициализация, `wait_for_db`, `SIGINT`/`SIGTERM`, `shutdown`) |
| `framework/network/` | `ProxyMode`, `ProxySettings`, `ProxyResolver`, `TelegramSessionFactory`, `build_telegram_session`, маскирование секретов |

---

## 3. Технологический стек

- **Python**: `>=3.12` (контейнер собран на `python:3.12-slim`)
- **Telegram Bot API**: `aiogram >=3.13,<4.0`
- **БД и миграции**: PostgreSQL `16` (`postgres:16-alpine`), `SQLAlchemy[asyncio] >=2.0.36`, `asyncpg >=0.30.0`, `alembic >=1.14.0`
- **Конфигурация**: `pydantic >=2.9.0`, `pydantic-settings >=2.6.0`
- **Тестирование**: `pytest >=8.4.0`, `pytest-asyncio >=1.0.0`
- **Контейнеризация**: Docker Engine + Docker Compose v2 (`Dockerfile`, `compose.yaml`; файлы совместимы со стандартом OCI / Podman Compose)

---

## 4. Требования к окружению

- Для контейнерного запуска: Docker Engine и Docker Compose v2 (на Windows — внутри WSL2, например Arch Linux).
- Для локального запуска и тестов: Python `>=3.12`, менеджер пакетов `uv` или `pip`.

---

## 5. Структура проекта

```text
multibot-framework/
├── framework/                  # Независимое ядро библиотеки (не импортирует bots/)
│   ├── __init__.py             # Публичные экспорты (from framework import ...)
│   ├── contracts/              # Контракты, состояния, исключения
│   ├── config/                 # Базовые Pydantic Settings
│   ├── database/               # DatabaseManager, Base, bot_table_name, middleware
│   ├── logging/                # Контекстное логирование и фильтры
│   ├── manager/                # BotRegistry, BotSupervisor, BotManager
│   ├── scheduler/              # Планировщик фоновых задач
│   └── lifecycle/              # MultiBotApplication и graceful shutdown
├── bots/                       # Бизнес-модули конкретных ботов
│   ├── __init__.py             # discover_bot_models() для Alembic
│   ├── registry.py             # Единое место подключения ботов
│   └── example_bot/            # Демонстрационный бот
│       ├── __init__.py
│       ├── config.py           # Настройки BOT_EXAMPLE_*
│       ├── models.py           # Модель ExampleUser (таблица example_bot_users)
│       ├── handlers/start.py   # Команда /start
│       ├── services/users.py   # Бизнес-логика работы с БД
│       ├── tasks.py            # Фоновая задача stats_heartbeat
│       └── router.py           # Сборка Router и register_example_bot()
├── migrations/                 # Alembic-миграции
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
├── tests/
│   ├── unit/                   # Модульные тесты с моками Telegram API и БД
│   └── integration/            # Интеграционные и стресс-тесты (включая live PostgreSQL)
├── main.py                     # Единая точка входа
├── pyproject.toml              # Зависимости, пакеты и настройки pytest
├── requirements.txt            # Runtime-зависимости для контейнера
├── alembic.ini
├── Dockerfile
├── compose.yaml                # postgres -> migrate -> app
├── .dockerignore
├── .env.example
└── .gitignore
```

---

## 6. Установка и настройка `.env`

Скопируйте шаблон конфигурации:

```bash
cp .env.example .env
```

В PowerShell:

```powershell
Copy-Item .env.example .env
```

Основные переменные `.env`:

| Переменная | Назначение | Значение по умолчанию |
|---|---|---|
| `APP_NAME`, `APP_ENV` | Имя и окружение (`dev` / `prod` / `test`) | `multibot`, `dev` |
| `SHUTDOWN_TIMEOUT` | Таймаут graceful shutdown (сек) | `15.0` |
| `DB_WAIT_TIMEOUT`, `DB_WAIT_INTERVAL` | Ожидание готовности PostgreSQL при старте | `30.0`, `2.0` |
| `TELEGRAM_PROXY_MODE` | Режим прокси: `direct` \| `global` \| `per_bot` | `global` |
| `TELEGRAM_PROXY` | Глобальный URL прокси (`http`, `socks4`, `socks5`) | пусто (без прокси) |
| `<BOT_NAME>_PROXY` | Индивидуальный прокси бота в режиме `per_bot` (например, `ECHO_BOT_PROXY`) | не задан |
| `POSTGRES_HOST`, `POSTGRES_PORT` | Адрес PostgreSQL (в Compose переопределяется на `postgres:5432`) | `127.0.0.1`, `5432` |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Учётные данные и БД PostgreSQL | `multibot`, `...`, `multibot` |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_ECHO` | Настройки пула SQLAlchemy | `10`, `10`, `false` |
| `LOG_LEVEL`, `LOG_FORMAT`, `LOG_BOT_FILTER` | Уровень (`INFO`/`DEBUG`), формат (`console`/`json`), фильтр ботов через запятую | `INFO`, `console`, пусто |
| `BOT_EXAMPLE_ENABLED`, `BOT_EXAMPLE_TOKEN`, `BOT_EXAMPLE_GREETING` | Настройки демонстрационного бота | `true`, токен, приветствие |

> Никогда не коммитьте `.env` и реальные токены в репозиторий. Для запуска с настоящим ботом замените `BOT_EXAMPLE_TOKEN` на токен от `@BotFather`, либо установите `BOT_EXAMPLE_ENABLED=false`, чтобы отключить демонстрационного бота.

---

## 7. Запуск через Docker Compose

В [compose.yaml](compose.yaml) определён строгий порядок старта сервисов:
1. `postgres` — запускается и проходит `healthcheck` (`pg_isready`).
2. `migrate` — одноразовый init-сервис (`restart: "no"`), выполняет `alembic upgrade head` и завершается с кодом `0`. Если миграция завершится с ошибкой, `app` не запустится.
3. `app` — запускается только после `migrate` (`condition: service_completed_successfully`) и стартует `python -u main.py`.

Сборка и запуск (в Linux / WSL2):

```bash
docker compose build
docker compose up -d
```

Проверка статуса и логов:

```bash
docker compose ps
docker compose logs -f app
docker compose logs migrate
```

Обновление после изменения кода или зависимостей:

```bash
docker compose build
docker compose up -d
```

---

## 8. Запуск без Docker (локальная разработка)

1. Создайте виртуальное окружение и установите зависимости (Python `>=3.12`):

```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

Или через стандартный `pip`:

```bash
python -m venv .venv
source .venv/bin/activate   # Linux/WSL2 (в Windows: .venv\Scripts\activate)
pip install -e ".[dev]"
```

2. Убедитесь, что PostgreSQL доступен (например, поднят только контейнер БД):

```bash
docker compose up -d --wait postgres
```

3. Примените миграции и запустите приложение:

```bash
alembic upgrade head
python main.py
```

---

## 9. Миграции Alembic

Alembic настроен в асинхронном режиме в [migrations/env.py](migrations/env.py) и автоматически импортирует все `bots/<bot_name>/models.py` через `discover_bot_models()`.

Применить все миграции:

```bash
alembic upgrade head
```

Создать новую миграцию после добавления или изменения моделей бота:

```bash
alembic revision --autogenerate -m "describe_change"
```

Проверить текущую ревизию и откатить последнюю миграцию:

```bash
alembic current
alembic downgrade -1
```

Внутри Docker (при работающем или остановленном `app`):

```bash
docker compose run --rm migrate alembic upgrade head
docker compose run --rm migrate alembic current
```

---

## 10. Запуск тестов

Все модульные тесты (без живого PostgreSQL и без запросов к Telegram API):

```bash
pytest tests/unit -v
```

Полный набор (unit + integration + stress; требует доступный PostgreSQL согласно `.env`):

```bash
pytest tests -v
```

Только интеграционные тесты:

```bash
pytest -m integration -v
```

В Windows с использованием `.venv`:

```powershell
.venv\Scripts\pytest.exe tests\unit -v
.venv\Scripts\pytest.exe tests -v
```

---

## 11. Добавление нового Telegram-бота (без правки ядра)

Для подключения нового бота (например, `notes_bot`) редактировать `framework/` не требуется.

### Шаг 1. Создайте пакет `bots/notes_bot/`

1. **`bots/notes_bot/config.py`** — настройки с уникальным `env_prefix`:

```python
from pydantic_settings import SettingsConfigDict
from framework import BotSettingsBase


class NotesBotSettings(BotSettingsBase):
    model_config = SettingsConfigDict(
        env_prefix="BOT_NOTES_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
    )
    max_notes: int = 100
```

2. **`bots/notes_bot/models.py`** (при необходимости хранения в БД) — используйте общий `Base` и префикс `bot_table_name`:

```python
from sqlalchemy import BigInteger, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from framework import Base, bot_table_name


class NoteRecord(Base):
    __tablename__ = bot_table_name("notes_bot", "records")

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    text: Mapped[str] = mapped_column(String(500), nullable=False)
```

3. **`bots/notes_bot/router.py`** — фабрика `Router` и функция регистрации:

```python
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bots.notes_bot.config import NotesBotSettings
from framework import BotContext, BotManager


def create_notes_router() -> Router:
    router = Router(name="notes_bot")

    @router.message(CommandStart())
    async def cmd_start(
        message: Message,
        session: AsyncSession,
        bot_context: BotContext,
        bot_config: NotesBotSettings,
    ) -> None:
        _ = (session, bot_config)
        await message.answer(f"Привет от {bot_context.name}!")

    return router


def register_notes_bot(manager: BotManager) -> None:
    cfg = NotesBotSettings()
    manager.register(
        name="notes_bot",
        token=cfg.token,
        router=create_notes_router(),
        enabled=cfg.enabled,
        config=cfg,
        inject_db_session=True,
    )
```

### Шаг 2. Подключите бота в `bots/registry.py`

```python
from bots.example_bot import register_example_bot
from bots.notes_bot.router import register_notes_bot
from framework import BotManager


def register_bots(manager: BotManager) -> None:
    register_example_bot(manager)
    register_notes_bot(manager)
```

### Шаг 3. Добавьте переменные в `.env` и создайте миграцию

```env
BOT_NOTES_ENABLED=true
BOT_NOTES_TOKEN=987654321:REPLACE_WITH_SECOND_BOT_TOKEN
```

Если добавлены таблицы в `models.py`:

```bash
alembic revision --autogenerate -m "add notes_bot tables"
alembic upgrade head
```

---

## 12. Пример регистрации двух независимых ботов

```python
from aiogram import Router
from framework import BotManager, RestartPolicy


def register_bots(manager: BotManager) -> None:
    manager.register(
        name="calendar_bot",
        token="111111:TOKEN_CALENDAR",
        router=Router(name="calendar"),
        dependencies={"timezone": "UTC"},
        restart_policy=RestartPolicy(initial_delay=2.0, max_delay=60.0),
    )
    manager.register(
        name="support_bot",
        token="222222:TOKEN_SUPPORT",
        router=Router(name="support"),
        inject_db_session=False,
    )
```

Оба бота получат отдельные `Bot`, `Dispatcher`, `MemoryStorage`, изолированные задачи-супервизоры и независимые параметры DI.

---

## 13. Принципы DI, PostgreSQL и фоновых задач

### Dependency Injection
- `BotSupervisor` автоматически помещает в `dp.workflow_data`:
  - `bot_context: BotContext` (`name`, `config`, `db`, `logger`, `scheduler`, `bot`),
  - `bot_config` (если передан `config`),
  - `db: DatabaseManager` (если БД включена),
  - любые пользовательские ключи из `dependencies` (словарь или `callable(BotContext) -> dict`).
- В обработчиках `aiogram` достаточно указать нужные имена в параметрах функции.

### Работа с PostgreSQL
- При `inject_db_session=True` middleware `DbSessionMiddleware` открывает `AsyncSession` в транзакции (`commit` при успехе, `rollback` при исключении) и передаёт `session` в обработчик.
- Для ручного управления вне обработчиков используйте `async with db.session() as session:` или `async with db.transaction() as session:`.
- Для разделения таблиц ботов в одной БД всегда используйте `bot_table_name("<bot_name>", "<table_name>")`.

### Фоновые задачи
- Передавайте `BackgroundTaskSpec` в `manager.register(..., background_tasks=[...])` (задача привязана к жизненному циклу конкретного бота) или регистрируйте системные задачи через `scheduler.register_task(..., owner="core")`.
- Каждая задача выполняется в отдельной корутине, не блокирует polling, изолирует ошибки (`restart_on_error`) и отменяется при остановке бота или приложения.

---

## 13.5. Централизованная система прокси (`framework/network/`)

Подключение к Telegram Bot API управляется централизованно через `ProxySettings`, `ProxyResolver` и `TelegramSessionFactory`. Бизнес-логика ботов о прокси не знает; каждый бот всегда получает собственный экземпляр `AiohttpSession`.

### Режимы работы (`TELEGRAM_PROXY_MODE`)

| Режим | Поведение |
|---|---|
| `direct` | Все боты подключаются напрямую (`AiohttpSession()`). Переменные `TELEGRAM_PROXY`, `<BOT>_PROXY` и `BotDefinition.proxy` игнорируются. |
| `global` (по умолчанию) | Все боты используют глобальный `TELEGRAM_PROXY`, если он задан; иначе подключаются напрямую. |
| `per_bot` | Для каждого бота разрешается собственный прокси с fallback на `TELEGRAM_PROXY`. |

### Приоритет настроек в режиме `per_bot`
1. Программный `proxy` в `BotDefinition` / `manager.register(..., proxy=...)` или `BotSettingsBase.proxy` (`BOT_<NAME>_PROXY`).
2. Словарь `ProxySettings.per_bot_proxies[bot_name]` (ключи нормализуются: `strip()`, `lower()`, `-` → `_`).
3. Переменная окружения `<BOT_NAME>_PROXY` (например, `ECHO_BOT_PROXY`, `NOTES_BOT_PROXY`, `COUNTER_BOT_PROXY`).
4. Глобальный `TELEGRAM_PROXY` (fallback).
5. Прямое подключение (`None`), если не задан ни один прокси.

### Примеры конфигурации `.env`

Глобальный прокси для всех ботов:
```env
TELEGRAM_PROXY_MODE=global
TELEGRAM_PROXY=http://proxy.example.com:8080
```

Индивидуальные прокси с fallback:
```env
TELEGRAM_PROXY_MODE=per_bot
TELEGRAM_PROXY=http://fallback.example.com:8080
ECHO_BOT_PROXY=http://proxy1.example.com:8080
NOTES_BOT_PROXY=socks5://proxy2.example.com:1080
# counter_bot автоматически получит fallback http://fallback.example.com:8080
```

Принудительное отключение прокси:
```env
TELEGRAM_PROXY_MODE=direct
```

> Поддерживаются схемы `http://`, `socks4://` и `socks5://` (ограничение `aiogram`/`aiohttp-socks`: схема `https://` для URL прокси не поддерживается и отклоняется при валидации конфигурации). Учётные данные `user:password` в URL автоматически маскируются в логах и сообщениях об ошибках.

### Добавление нового бота с индивидуальным прокси
Новый бот (например, `calendar_bot`) не требует правок ядра или `framework/network/`:
- Достаточно задать `CALENDAR_BOT_PROXY=socks5://proxy.example.com:1080` в `.env` при `TELEGRAM_PROXY_MODE=per_bot`, **или**
- Передать `proxy=...` в `manager.register(name="calendar_bot", ..., proxy=...)` / через `BOT_CALENDAR_PROXY` в подклассе `BotSettingsBase`.

---

## 14. Остановка приложения и Graceful Shutdown

Остановка в Docker Compose (отправка `SIGTERM` с ожиданием до `15` секунд):

```bash
docker compose stop -t 15 app
```

Полная остановка стека (без удаления тома `pgdata`):

```bash
docker compose down
```

При получении `SIGINT` или `SIGTERM` `MultiBotApplication` последовательно:
1. Останавливает polling всех активных ботов и закрывает их HTTP-сессии `aiohttp`.
2. Отменяет и дожидается завершения фоновых задач `SchedulerManager`.
3. Закрывает пул соединений `DatabaseManager.dispose()`.

---

## 15. Типичные проблемы и решения

| Проблема | Причина и решение |
|---|---|
| `ConnectionRefusedError` / зависание `asyncpg` при подключении с Windows к WSL2 Docker через `localhost` | Windows резолвит `localhost` в IPv6 `::1`, где релей WSL2 может сбрасывать SSL-рукопожатие. Используйте `POSTGRES_HOST=127.0.0.1` в `.env`. |
| При запуске тестов из Windows пропадает связь с `postgres:5432` | WSL2 автоматически останавливается при отсутствии открытых сессий. Держите открытым терминал WSL2 на время локальной работы с БД. |
| `DuplicateBotTokenError` или `DuplicateBotNameError` | Один и тот же токен или имя указаны у двух ботов. Каждому боту нужен уникальный токен от `@BotFather`. |
| `BotRouterConflictError: Router is already attached` | Один экземпляр `Router` передан двум ботам или создан как глобальный синглтон при повторном вызове. Создавайте `Router` через функцию-фабрику. |
| `TelegramUnauthorizedError` и состояние `FAILED` | Токен отклонён Telegram API (например, placeholder в `.env.example`). Бот переходит в `FAILED`, остальные боты продолжают работу. |
| Ошибки вида `UndefinedTableError` до миграций | Миграции не применены. В Docker Compose используйте `docker compose up -d` (сервис `migrate` применит их автоматически до старта `app`), локально — `alembic upgrade head`. |
