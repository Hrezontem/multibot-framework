# MultiBot Framework

A modular Python framework for running multiple independent Telegram bots (`aiogram 3.x`) in a single `asyncio` process, application container, and shared PostgreSQL database.

Detailed project documentation: [ARCHITECTURE.md](ARCHITECTURE.md) · [SPEC.md](SPEC.md)

## Features

- **Single-process operation:** manage multiple bots through one `main.py` entry point and a shared event loop.
- **Bot isolation:** each bot has its own `Bot`, `Dispatcher`, `Router`, FSM storage, configuration, and error handlers.
- **Fault tolerance:** failures in one bot do not stop the application; temporary errors are handled with exponential backoff and jitter.
- **Lifecycle management:** fatal errors move a bot to the `FAILED` state; individual bots can be restarted with `restart_bot(name)`.
- **Shared infrastructure:** PostgreSQL, SQLAlchemy 2, Alembic, centralized logging, and an optional background task scheduler.
- **Registration safeguards:** checks for duplicate bot names and tokens, as well as `Router` conflicts.
- **Extensibility:** new bots can be added through `bots/registry.py` without modifying `framework/`.
- **Proxy support:** direct, global, or per-bot proxy configuration.

## Technology Stack and Requirements

- Python 3.12+
- aiogram 3.x
- PostgreSQL 16
- SQLAlchemy 2, asyncpg, Alembic
- Pydantic Settings 2
- pytest, pytest-asyncio
- Docker Engine and Docker Compose v2

For local development, Python 3.12+ and `uv` or `pip` are required.

## Project Structure

```text
multibot-framework/
├── framework/          # Independent framework core
│   ├── contracts/
│   ├── config/
│   ├── database/
│   ├── logging/
│   ├── manager/
│   ├── network/
│   ├── scheduler/
│   └── lifecycle/
├── bots/               # Telegram bot implementations
│   ├── registry.py     # Bot registration
│   └── example_bot/
├── migrations/         # Alembic migrations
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

## Quick Start

### 1. Prepare the configuration

Linux / WSL2:

```bash
cp .env.example .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

Set your example bot token in `.env`:

```env
BOT_EXAMPLE_ENABLED=true
BOT_EXAMPLE_TOKEN=your_telegram_bot_token
```

If you do not need the example bot, set `BOT_EXAMPLE_ENABLED=false`.

### 2. Build and run

```bash
docker compose build
docker compose up -d
```

Compose starts PostgreSQL, applies Alembic migrations, and starts the application only after migrations complete successfully.

Check service status and logs:

```bash
docker compose ps
docker compose logs -f app
```

Stop the stack:

```bash
docker compose down
```

## Configuration

The main settings are defined in `.env`. See `.env.example` for the complete list of available variables and their defaults.

| Variables | Description |
|---|---|
| `APP_NAME`, `APP_ENV` | Application name and environment |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | PostgreSQL connection settings |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_ECHO` | SQLAlchemy connection pool settings |
| `LOG_LEVEL`, `LOG_FORMAT`, `LOG_BOT_FILTER` | Log level, output format, and bot filter |
| `SHUTDOWN_TIMEOUT` | Graceful shutdown timeout |
| `TELEGRAM_PROXY_MODE`, `TELEGRAM_PROXY` | Proxy mode and global proxy URL |
| `BOT_EXAMPLE_ENABLED`, `BOT_EXAMPLE_TOKEN` | Example bot settings |

Never commit `.env` files containing secrets or real bot tokens.

## Adding a New Bot

The framework core does not depend on the bot implementations in `bots/`. To add a bot:

1. Create a `bots/<bot_name>/` package containing its configuration, handlers, and `Router`.
2. Implement a registration function that calls `manager.register(...)`.
3. Add the function to `bots/registry.py`.
4. Add the required environment variables and, if you introduce database tables, create an Alembic migration.

Minimal registration example:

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

Create a separate `Router` instance for each bot. Do not reuse the same instance across bots.

## Telegram API Proxy Configuration

Set `TELEGRAM_PROXY_MODE` to choose how bots connect to the Telegram API:

| Mode | Behavior |
|---|---|
| `direct` | All bots connect directly |
| `global` | All bots use `TELEGRAM_PROXY`, if configured |
| `per_bot` | Each bot can use its own proxy, with fallback to `TELEGRAM_PROXY` |

Example: one proxy for all bots:

```env
TELEGRAM_PROXY_MODE=global
TELEGRAM_PROXY=http://proxy.example.com:8080
```

Example: individual proxies:

```env
TELEGRAM_PROXY_MODE=per_bot
TELEGRAM_PROXY=http://fallback.example.com:8080
EXAMPLE_BOT_PROXY=socks5://proxy.example.com:1080
```

A proxy can also be supplied programmatically through `BotDefinition` or `manager.register(..., proxy=...)`. In `per_bot` mode, settings are resolved in this order: programmatic `proxy` → `per_bot_proxies` → `<BOT_NAME>_PROXY` environment variable → `TELEGRAM_PROXY` → direct connection.

Supported URL schemes are `http://`, `socks4://`, and `socks5://`. The `https://` proxy URL scheme is not supported. Credentials embedded in proxy URLs are masked in logs and error messages.

## Development

Create and activate a virtual environment, then install the project with development dependencies.

Linux / WSL2:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

A running PostgreSQL instance is required for local application startup:

```bash
alembic upgrade head
python main.py
```

Create and apply migrations:

```bash
alembic revision --autogenerate -m "describe_change"
alembic upgrade head
```

Run tests:

```bash
pytest tests/unit -v
pytest tests -v
```

The full test suite includes integration and stress tests and requires an accessible PostgreSQL database.

## Shutdown and Error Handling

On `SIGINT` or `SIGTERM`, the application performs a graceful shutdown: it stops bot polling and HTTP sessions, cancels and waits for background tasks, and closes the PostgreSQL connection pool.

Temporary network errors are handled by the restart mechanism with backoff. Fatal errors, such as `TelegramUnauthorizedError`, move the affected bot to the `FAILED` state without stopping the other bots.

## License

MIT. See [LICENSE](LICENSE).
