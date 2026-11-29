# ARCHITECTURE.md — MultiBot Framework for Telegram

## 1. Назначение и границы системы

**MultiBot Framework** — внутренняя модульная библиотека на Python 3.12+ для одновременного запуска и управления несколькими независимыми Telegram-ботами (`aiogram 3.x`) в одном процессе (`asyncio` event loop) и одном контейнере с общей инфраструктурой PostgreSQL.

Ключевые инварианты:
- **Zero business logic in core**: пакет `framework/` не импортирует `bots/` и не знает имён конкретных ботов.
- **No global mutable state**: реестр ботов, `AsyncEngine`, настройки и задачи принадлежат экземплярам `MultiBotApplication` / `BotManager` и передаются через Dependency Injection.
- **Process & Event Loop**: один процесс Python (`main.py`), один `asyncio` event loop, один контейнер приложения + отдельный контейнер PostgreSQL.
- **Failure Isolation**: необработанная ошибка одного бота (или его фоновой задачи) не останавливает остальные боты и не обрушивает процесс.

---

## 2. Высокоуровневая архитектура и компоненты

```mermaid
flowchart TB
    Main["main.py (Entrypoint)"] --> App["MultiBotApplication (Lifecycle & Signals)"]
    App --> Config["ConfigManager (Pydantic Settings)"]
    App --> Logging["LoggingSystem (ContextVar + Filters)"]
    App --> DB["DatabaseManager (SQLAlchemy 2 AsyncEngine + Pool)"]
    App --> Manager["BotManager (Registry + Supervisors)"]
    App --> Scheduler["SchedulerManager (Optional Async Tasks)"]

    Manager --> SupA["BotSupervisor [bot_a]"]
    Manager --> SupB["BotSupervisor [bot_b]"]

    SupA --> BotA["aiogram Bot + Dispatcher + Routers"]
    SupB --> BotB["aiogram Bot + Dispatcher + Routers"]

    BotA -.->|DI: BotContext / db| DB
    BotB -.->|DI: BotContext / db| DB
    SupA -.->|bot-scoped tasks| Scheduler
    SupB -.->|bot-scoped tasks| Scheduler
```

### 2.1. Описание компонентов

| Компонент | Модуль | Ответственность |
|---|---|---|
| **Application / Lifecycle** | `framework/lifecycle/` | Инициализация инфраструктуры (`logging`, `db`), ожидание готовности PostgreSQL (`wait_for_db`), обработка `SIGINT`/`SIGTERM`, оркестрация `startup` → `run` → `graceful shutdown` с таймаутом. |
| **Contracts / Interfaces** | `framework/contracts/` | Публичные контракты: `BotDefinition`, `BotContext`, `BotState`, `RestartPolicy`, `BackgroundTaskSpec`, протоколы и иерархия исключений ядра. |
| **BotManager & Supervisor** | `framework/manager/` | Регистрация ботов, валидация уникальности `name` и `token`, создание изолированных `Bot` + `Dispatcher`, запуск/остановка/перезапуск отдельных ботов, backoff при временных ошибках, изоляция сбоев. |
| **Config Manager** | `framework/config/` | Базовые классы `Pydantic Settings` (`AppSettings`, `DatabaseSettings`, `LoggingSettings`, `BotSettingsBase`). Валидация при старте, `SecretStr` для токенов/паролей. |
| **Database Manager** | `framework/database/` | Единый `AsyncEngine` + `async_sessionmaker`, управление пулом, контекстные менеджеры `session()` / `transaction()`, базовый `DeclarativeBase` с `naming_convention`, хелпер префиксов таблиц, DI-middleware для `aiogram`, поддержка Alembic. |
| **Logging System** | `framework/logging/` | Централизованная настройка `logging`, проброс `bot_name` и `component` через `contextvars`, форматтеры (`console` / `json`), фильтр событий по имени бота. |
| **Scheduler (Optional)** | `framework/scheduler/` | Необязательный легковесный планировщик поверх `asyncio`: регистрация периодических и фоновых корутин (app-level и bot-level), неблокирующее выполнение, изоляция ошибок, отмена при остановке. |

---

## 3. Жизненный цикл и изоляция отказов

### 3.1. Состояния бота (`BotState`)

```mermaid
stateDiagram-v2
    [*] --> REGISTERED
    REGISTERED --> DISABLED: enabled=False
    REGISTERED --> STARTING: start()
    STARTING --> RUNNING: polling started
    STARTING --> BACKOFF: transient error
    RUNNING --> BACKOFF: transient polling error
    RUNNING --> FAILED: fatal error (e.g. Unauthorized)
    BACKOFF --> STARTING: delay elapsed
    BACKOFF --> STOPPING: stop()
    RUNNING --> STOPPING: stop() / restart()
    STOPPING --> STOPPED: session & tasks closed
    STOPPED --> STARTING: restart()
    FAILED --> STARTING: manual restart()
```

### 3.2. Механизм изоляции

1. **Изоляция `Dispatcher` и `Bot`**:
   - Каждый бот получает собственный `aiogram.Bot` (собственный `AiohttpSession`) и собственный `aiogram.Dispatcher` (собственное `FSMStorage`, дерево `Router`, middleware, error handlers).
   - Запуск polling выполняется через `dp.start_polling(bot, handle_signals=False, ...)` — перехват сигналов ОС отключён внутри `aiogram`, чтобы несколько `Dispatcher` не конфликтовали за `SIGINT`/`SIGTERM`.
2. **Изоляция `asyncio` задач**:
   - Не используется общий `asyncio.TaskGroup` для всех ботов напрямую, так как необработанное исключение в одной задаче `TaskGroup` отменяет все остальные задачи группы.
   - Каждый бот управляется собственной задачей-супервизором (`BotSupervisor`), которая перехватывает исключения внутри себя.
3. **Стратегия перезапуска (`RestartPolicy`)**:
   - *Временные ошибки* (`TelegramNetworkError`, `TelegramServerError`, `aiohttp.ClientError`, `TimeoutError`, `OSError`): экспоненциальный backoff с jitter (`initial_delay` → `max_delay`, настраиваемый `max_retries` или бесконечный retry для сетевых сбоев).
   - *Фатальные ошибки* (`TelegramUnauthorizedError`, невалидный токен/конфигурация): немедленный переход в `FAILED` без бесконечного цикла запросов к Telegram API; остальные боты продолжают работу.
4. **Защита от конфликта polling**:
   - При регистрации проверяется уникальность `name` и SHA-256 от `token` (без логирования открытого секрета). Дубликаты отклоняются до запуска polling.
   - У одного `BotSupervisor` в каждый момент может быть только одна активная polling-задача.

---

## 4. Dependency Injection и работа с БД

1. При создании runtime бота формируется `BotContext`:
   - `name: str`
   - `config: BaseModel | None`
   - `db: DatabaseManager | None`
   - `logger: logging.Logger`
   - `scheduler: SchedulerManager | None`
2. В `Dispatcher` пробрасываются:
   - Зависимости в `workflow_data` (`bot_context`, `db`, `bot_config`, пользовательские `dependencies`).
   - Внутренний middleware `LoggingContextMiddleware` (устанавливает `ContextVar` `bot_name` и `component` на время обработки апдейта).
   - Опциональный `DbSessionMiddleware` (если `db` подключён и у бота `inject_db_session=True`): открывает `AsyncSession` на время апдейта с автоматическим `commit` при успехе и `rollback` при исключении.
3. **Разделение таблиц в общей PostgreSQL**:
   - Единая БД PostgreSQL (`public` схема), единый `AsyncEngine` и пул соединений.
   - Бизнес-модели каждого бота располагаются в `bots/<bot_name>/models/` и наследуются от общего `framework.database.Base`.
   - Логическая изоляция достигается через **префикс имени таблицы** (`<bot_name>_<entity>`, хелпер `bot_table_name(bot_name, table)`), что упрощает права доступа и миграции Alembic без управления множественными схемами.

---

## 5. Конфигурация и логирование

### 5.1. Конфигурация (Pydantic Settings)
- Ядро предоставляет базовые классы настроек и не содержит полей конкретных ботов.
- Каждый бот определяет свой класс `Settings(BotSettingsBase)` с уникальным `env_prefix` (например, `BOT_EXAMPLE_`), содержащий `token`, `enabled` и специфичные параметры бота.
- При старте валидируются общие настройки (`AppSettings`, `DatabaseSettings`, `LoggingSettings`) и настройки всех подключённых ботов.

### 5.2. Логирование
- Поля каждой записи: `timestamp`, `level`, `bot`, `component`, `logger`, `message`, `exception` (при наличии).
- Контекст (`bot`, `component`) хранится в `contextvars.ContextVar` — автоматически наследуется дочерними корутинами и фоновыми задачами конкретного бота.
- Фильтрация по боту на уровне конфигурации (`LOG_BOT_FILTER=example_bot,calendar`) и формат (`console` / `json`).

---

## 6. Структура каталогов (обоснованное уточнение)

Пакеты `core`, `bot_manager`, `interfaces` объединены в `contracts/` и `manager/`, чтобы избежать лишней вложенности и циклических импортов.

```text
multibot-framework/
├── framework/
│   ├── __init__.py              # Публичный API фреймворка
│   ├── contracts/               # BotDefinition, BotContext, BotState, RestartPolicy, exceptions
│   ├── config/                  # AppSettings, DatabaseSettings, LoggingSettings, BotSettingsBase
│   ├── database/                # DatabaseManager, Base, bot_table_name, DbSessionMiddleware, healthcheck
│   ├── logging/                 # setup_logging, contextvars, formatters, BotLogFilter
│   ├── manager/                 # BotManager, BotRegistry, BotSupervisor
│   ├── scheduler/               # SchedulerManager, BackgroundTaskSpec (опционально)
│   └── lifecycle/               # MultiBotApplication, signal handling, graceful shutdown
├── bots/
│   ├── __init__.py
│   ├── registry.py              # Точка сборки ботов (подключение без правок ядра)
│   └── example_bot/             # Демонстрационный бот
│       ├── __init__.py
│       ├── config.py            # ExampleBotSettings(BotSettingsBase)
│       ├── models.py            # SQLAlchemy модели с префиксом example_bot_
│       ├── handlers/
│       │   └── start.py
│       ├── services/
│       └── router.py
├── migrations/                  # Alembic (env.py, versions/)
├── tests/
│   ├── unit/
│   └── integration/
├── main.py                      # Единая точка входа
├── pyproject.toml               # Зависимости, метаданные, настройки pytest
├── requirements.txt             # Фиксация зависимостей для контейнерной сборки
├── alembic.ini
├── Dockerfile                   # Образ приложения (non-root, exec CMD)
├── compose.yaml                 # app + postgres, healthcheck, network, volume
├── .env.example
├── .gitignore
├── ARCHITECTURE.md
├── SPEC.md
└── README.md
```

---

## 7. Риски и ограничения

1. **Docker/Podman на рабочей машине**: на Windows-хосте `docker` не установлен в `PATH`; контейнерный запуск выполняется в целевом окружении (WSL2 / Docker Engine) и совместим с Docker Compose v2 и Podman Compose.
2. **Конфликт `handle_signals` в `aiogram 3.x`**: решается явным `handle_signals=False` в `start_polling` и единым обработчиком сигналов в `MultiBotApplication`.
3. **Готовность PostgreSQL при старте**: `MultiBotApplication` выполняет собственное ожидание `wait_for_db()` с retry/backoff перед запуском ботов в дополнение к `depends_on: condition: service_healthy`.
4. **Ограничения одного процесса**: все боты делят event loop — блокирующие синхронные вызовы в обработчиках или фоновых задачах запрещены.
5. **Транспорт v1**: Long Polling (`start_polling`); webhook-мультиплексор оставлен за рамками v1.
