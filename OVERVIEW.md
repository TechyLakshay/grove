# Grove: What Exists So Far

A plain-language map of what is built, what each part does, and who wrote it (us or a library).
Status: Phase 0 done, Phase 1 tasks 1.1 to 1.11 done (1.7 cost tracking deferred). Grove chats through
an HTTP API (`POST /chat`) and remembers each conversation. Telegram comes next.

## The big picture

Grove will be a personal AI agent that runs on your own machine, talks to you on Telegram,
remembers you, and works in the background. Right now only the **foundation** and the
**model layer** (picking and building LLMs) exist.

```
You (later: Telegram / API)
        |
        v
   Agent (later: LangGraph)
        |
        v
   ModelRouter  <-- built (grove/models/)
        |   reads config/models.yaml + API keys from .env
        v
   LangChain init_chat_model / init_embeddings
        |
        v
   Groq / OpenAI / Google / Anthropic / Ollama APIs
```

## Who does what

| Job | Done by | Where |
|---|---|---|
| Talking to LLM APIs (HTTP, streaming, tool calls, tokens) | **LangChain** + provider packages (`langchain-groq`, `langchain-openai`, ...) | called from `grove/models/router.py` |
| Knowing which providers exist, their key names, embeddings support, prices | **Our code** | `grove/models/providers.py` |
| Choosing which model each task uses | **Our config file** | `config/models.yaml` |
| Loading and checking that config at startup | **Our code**, validated with **Pydantic** | `grove/models/config.py` |
| Handing the right model to the rest of the app | **Our code** (`ModelRouter`) | `grove/models/router.py` |
| Reading settings from `.env` | **pydantic-settings** + **python-dotenv**, wrapped by our code | `grove/core/config.py` |
| Logging | **structlog**, configured by our code | `grove/core/logging.py` |
| Database and cache | **Postgres + pgvector**, **Redis** in Docker | `docker-compose.yml` |
| Tables (users, conversations, messages) | **SQLAlchemy** classes, created by **Alembic** migrations | `grove/core/database.py`, `migrations/` |
| Code quality and secret checks | **Ruff**, **pre-commit**, **gitleaks**, **GitHub Actions** | `pyproject.toml`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml` |
| Packages and Python version | **uv** | `pyproject.toml`, `uv.lock`, `.python-version` |
| Tests | **pytest** | `tests/` |

**In short:** LangChain does the talking to providers. Our code decides *which* provider and model,
checks everything is set up, and hides LangChain from the rest of Grove.

## How a model request works (step by step)

1. **Startup:** `load_settings()` reads `.env`. `load_models_config()` reads `config/models.yaml`.
2. **Check:** `ModelRouter(...)` runs `check_models_setup()`. If a key is missing, a package is not
   installed, or the embedding provider has no embeddings, Grove stops with one clear error
   listing every problem.
3. **Use:** code calls `router.get_model(TaskType.CHAT)`.
4. The router looks up the task in the config (for example `chat -> groq / openai/gpt-oss-120b`),
   finds the `groq` adapter, and calls LangChain's `init_chat_model(...)` with the API key.
5. If the task has `fallbacks`, each one is built too and attached with LangChain's
   `.with_fallbacks()`. When the main model fails (provider down, rate limit), the next one answers.
6. The built model is cached, so the next call reuses it.

## Current model choices (`config/models.yaml`)

| Task | Provider | Model | Used for |
|---|---|---|---|
| chat | groq (fallback: google `gemini-3.8-flash`) | `openai/gpt-oss-120b` | normal replies, fast |
| planning | openai | `gpt-6.1-sol` (ID not yet confirmed) | harder multi-step thinking |
| extraction | groq | `openai/gpt-oss-20b` | pulling facts out of text, cheap |
| embedding | google | `gemini-embedding-001` | turning text into vectors for memory search |

Switching a provider means editing this file and adding that provider's key to `.env`. No code changes.

## Files, one line each

**Our code**
- `grove/core/config.py`: app settings (environment, log level, Postgres, Redis) from `.env`.
- `grove/core/logging.py`: JSON logs in production, readable logs in development.
- `grove/core/database.py`: the `users`, `conversations`, `messages` tables and the async DB connection.
- `grove/memory/conversations.py`: `ConversationStore`, which saves messages and loads the last 20 of a conversation.
- `grove/api/chat.py`: `POST /chat`, which streams the reply as Server-Sent Events, plus `ChatService`.
- `grove/api/app.py`: the FastAPI app; builds all services at startup. Run: `uv run uvicorn grove.api.app:create_app --factory`.
- `migrations/`: Alembic migrations. Run `uv run alembic upgrade head` after pulling new ones.
- `grove/models/providers.py`: the list of supported providers and a registry to look them up.
- `grove/models/config.py`: task types, loading `models.yaml`, startup checks.
- `grove/models/router.py`: `ModelRouter`, which builds and caches models.
- `grove/{api,agent,memory,tools,workers,learning,bots}/`: empty folders for later phases.

**Config and infrastructure**
- `config/models.yaml`: which provider and model each task uses.
- `.env.example`: template for settings and API keys (copy to `.env`, never commit `.env`).
- `docker-compose.yml`: Postgres (with pgvector) on port 5434 locally, and Redis.
- `pyproject.toml`: package name `grove-agent`, dependencies, provider extras, Ruff and pytest settings.
- `.pre-commit-config.yaml`: runs Ruff and gitleaks before every commit.
- `.github/workflows/ci.yml`: runs lint, format check, tests, and a secret scan on every push.

**Docs**
- `CLAUDE.md`: project rules and architecture.
- `TASKS.md`: the step-by-step task list.
- `OVERVIEW.md`: this file.

**Tests** (76 passing, no real API calls; database tests use a separate `grove_test` database)
- `tests/test_config.py`, `tests/test_logging.py`, `tests/test_database.py`
- `tests/api/test_chat_api.py`, `tests/memory/test_conversations.py`
- `tests/models/test_providers.py`, `test_models_config.py`, `test_router.py`

## What is not built yet

| Coming | Task | Will use |
|---|---|---|
| Token usage, cost, monthly budget | 1.7 | our code + Postgres |
| Telegram bot, owner-only | 1.12, 1.13 | python-telegram-bot |
| Agent loop, approvals | Phase 2+ | LangGraph |
| Long-term memory | Phase 2+ | our code + pgvector |
| Tools, background goals, learning | later phases | see `TASKS.md` |

## What you still need to do

1. `git push` (local `main` is ahead of GitHub), then check CI.
2. Add `GROQ_API_KEY`, `OPENAI_API_KEY`, and `GOOGLE_API_KEY` to `.env`.
3. Confirm the OpenAI planning model ID in `config/models.yaml`.
