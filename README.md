# MultiBot Framework

Модульный Python-фреймворк для запуска нескольких независимых Telegram-ботов (`aiogram 3.x`) в одном процессе `asyncio`, одном контейнере приложения и с общей базой данных PostgreSQL.

Подробности реализации: [ARCHITECTURE.md](ARCHITECTURE.md) · [SPEC.md](SPEC.md)

## Возможности

- **Единый запуск:** управление несколькими ботами через один `main.py` и общий event loop.
- **Изоляция:** у каждого бота собственные `Bot`, `Dispatcher`, `Router`, FSM-хранилище, конфигурация и обработчики ошибок.
- **Устойчивость:** сбои отдельных ботов не останавливают приложение; временные ошибки обрабатываются через exponential backoff с jitter.
- **Управление состоянием:** фатальные ошибки переводят бота в `FAILED`; доступен точечный `restart_bot(name)`.
- **Общая инфраструктура:** PostgreSQL, SQLAlchemy 2, Alembic, централизованное логирование и необязательный планировщик фоновых задач.
- **Безопасная регистрация:** проверка уникальности имён и токенов, а также конфликтов `Router`.
- **Расширяемость:** новые боты подключаются через `bots/registry.py` без изменения `framework/`.
- **Прокси:** прямое, общее или индивидуальное подключение для каждого бота.

## Технологии и требования

- Python 3.12+
- aiogram 3.x
- PostgreSQL 16
- SQLAlchemy 2, asyncpg, Alembic
- Pydantic Settings 2
- pytest, pytest-asyncio
- Docker Engine и Docker Compose v2

Для локального запуска также понадобятся Python 3.12+ и `uv` или `pip`.

## Структура проекта

```text
multibot-framework/
├── framework/          # Независимое ядро
│   ├── contracts/
│   ├── config/
│   ├── database/
│   ├── logging/
│   ├── manager/
│   ├── network/
│   ├── scheduler/
│   └── lifecycle/
├── bots/               # Реализации Telegram-ботов
│   ├── registry.py     # Регистрация ботов
│   └── example_bot/
├── migrations/         # Миграции Alembic
├── tests/
│   ├── unit/
│   └── integration/
├── main.py
├── compose.yaml
├── Dockerfile
├── alembic.ini
├── pyproject.toml
├── requirements.txt
└── .env.example
```

## Быстрый запуск

### 1. Подготовьте конфигурацию

Linux / WSL2:

```bash
cp .env.example .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

Укажите токен демонстрационного бота в `.env`:

```env
BOT_EXAMPLE_ENABLED=true
BOT_EXAMPLE_TOKEN=your_telegram_bot_token
```

Если демонстрационный бот не нужен, установите `BOT_EXAMPLE_ENABLED=false`.

### 2. Запустите приложение

```bash
docker compose build
docker compose up -d
```

Compose запускает PostgreSQL, применяет миграции Alembic и только после их успешного завершения запускает приложение.

Проверить состояние и логи:

```bash
docker compose ps
docker compose logs -f app
```

Остановить приложение:

```bash
docker compose down
```

## Конфигурация

Основные параметры задаются в `.env`. Полный перечень значений по умолчанию находится в `.env.example`.

| Переменные | Назначение |
|---|---|
| `APP_NAME`, `APP_ENV` | Имя приложения и окружение |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Подключение к PostgreSQL |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_ECHO` | Настройки пула SQLAlchemy |
| `LOG_LEVEL`, `LOG_FORMAT`, `LOG_BOT_FILTER` | Уровень, формат и фильтрация логов |
| `SHUTDOWN_TIMEOUT` | Таймаут graceful shutdown |
| `TELEGRAM_PROXY_MODE`, `TELEGRAM_PROXY` | Режим и общий адрес прокси |
| `BOT_EXAMPLE_ENABLED`, `BOT_EXAMPLE_TOKEN` | Настройки демонстрационного бота |

Не добавляйте `.env` и реальные токены в Git.

## Подключение нового бота

Ядро не зависит от бизнес-модулей в `bots/`. Чтобы добавить бота:

1. Создайте пакет `bots/<bot_name>/` с конфигурацией, обработчиками и `Router`.
2. Реализуйте функцию регистрации, которая вызывает `manager.register(...)`.
3. Подключите её в `bots/registry.py`.
4. Добавьте переменные окружения и, если нужны новые таблицы, создайте миграцию Alembic.

Пример регистрации:

```python
from aiogram import Router
from framework import BotManager

def register_notes_bot(manager: BotManager) -> None:
    manager.register(
        name="notes_bot",
        token="YOUR_BOT_TOKEN",
        router=Router(name="notes_bot"),
    )
```

Создавайте отдельный экземпляр `Router` для каждого бота. Не используйте один экземпляр `Router` повторно.

## Прокси для Telegram API

Режим задаётся через `TELEGRAM_PROXY_MODE`:

| Режим | Поведение |
|---|---|
| `direct` | Все боты подключаются напрямую |
| `global` | Все боты используют `TELEGRAM_PROXY`, если он задан |
| `per_bot` | Для каждого бота используется индивидуальный прокси с fallback на `TELEGRAM_PROXY` |

Пример общего прокси:

```env
TELEGRAM_PROXY_MODE=global
TELEGRAM_PROXY=http://proxy.example.com:8080
```

Пример индивидуальных прокси:

```env
TELEGRAM_PROXY_MODE=per_bot
TELEGRAM_PROXY=http://fallback.example.com:8080
EXAMPLE_BOT_PROXY=socks5://proxy.example.com:1080
```

Индивидуальный прокси также можно передать программно через `BotDefinition` или `manager.register(..., proxy=...)`. В режиме `per_bot` настройки применяются в следующем порядке: программный `proxy` → `per_bot_proxies` → переменная `<BOT_NAME>_PROXY` → `TELEGRAM_PROXY` → прямое подключение.

Поддерживаются схемы `http://`, `socks4://` и `socks5://`. Схема `https://` для URL прокси не поддерживается. Учётные данные в URL маскируются в логах и сообщениях об ошибках.

## Разработка

Установка зависимостей:

```bash
uv venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

Локальный запуск требует доступного PostgreSQL:

```bash
alembic upgrade head
python main.py
```

Миграции:

```bash
alembic upgrade head
alembic revision --autogenerate -m "describe_change"
```

Тесты:

```bash
pytest tests/unit -v
pytest tests -v
```

Полный набор тестов включает интеграционные и стресс-тесты и требует доступного PostgreSQL.

## Остановка и обработка ошибок

При получении `SIGINT` или `SIGTERM` приложение выполняет graceful shutdown: останавливает polling и HTTP-сессии ботов, завершает фоновые задачи и закрывает пул соединений PostgreSQL.

Временные сетевые ошибки обрабатываются механизмом повторных запусков с backoff. Фатальные ошибки, например `TelegramUnauthorizedError`, переводят соответствующего бота в `FAILED`, не останавливая остальные.

## Лицензия

MIT. См. файл [LICENSE](LICENSE).
