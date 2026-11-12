"""The FastAPI app: builds Grove's services at startup and serves the API.

Run it with: uv run uvicorn grove.api.app:create_app --factory
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from grove.api.chat import ChatService, chat_router, load_identity
from grove.bots.telegram import TelegramBot
from grove.core.config import Settings, create_clock, load_environment, load_settings
from grove.core.database import (
    check_database_connection,
    create_database_engine,
    create_session_factory,
)
from grove.core.logging import configure_logging, get_logger
from grove.memory.conversations import ConversationStore
from grove.memory.extraction import MemoryExtractor
from grove.memory.preferences import UserFile
from grove.memory.service import MemoryService
from grove.memory.tasks import TaskService
from grove.models.config import load_models_config
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the services once at startup and close the database pool at shutdown."""
    settings = load_settings()
    configure_logging(settings.log_level, settings.app_env)
    models_config = load_models_config(settings.models_config_path)
    model_router = ModelRouter(models_config, build_default_registry(), load_environment())
    engine = create_database_engine(settings.database_url)
    await check_database_connection(engine)
    # Read once now, so a missing identity file stops startup instead of the first message.
    await load_identity(settings.identity_path)
    session_factory = create_session_factory(engine)
    user_file = UserFile(settings.grove_data_path)
    # Gives a new owner a user.md to fill in, and moves an old preferences.md into it.
    await user_file.create_if_missing()
    clock = create_clock(settings)
    memory_service = MemoryService(session_factory, model_router, user_file, clock)
    task_service = TaskService(session_factory, clock)
    chat_service = ChatService(
        ConversationStore(session_factory),
        model_router,
        memory_service,
        task_service,
        MemoryExtractor(model_router, memory_service, task_service),
        settings.identity_path,
        clock,
    )
    app.state.chat_service = chat_service
    telegram_bot = build_telegram_bot(settings, chat_service, memory_service, task_service)
    if telegram_bot is not None:
        await telegram_bot.start()
    logger.info("grove_started", environment=settings.app_env)
    yield
    if telegram_bot is not None:
        await telegram_bot.stop()
    # Let running extractions finish, so nothing learned from the last messages is lost.
    await chat_service.wait_for_background_tasks()
    await engine.dispose()


def build_telegram_bot(
    settings: Settings,
    chat_service: ChatService,
    memory_service: MemoryService,
    task_service: TaskService,
) -> TelegramBot | None:
    """Create the Telegram bot, or return None when no bot token is set."""
    if settings.telegram_bot_token is None:
        logger.info("telegram_bot_disabled", reason="TELEGRAM_BOT_TOKEN is not set")
        return None
    token = settings.telegram_bot_token.get_secret_value()
    return TelegramBot(
        token, settings.telegram_owner_id, chat_service, memory_service, task_service
    )


def create_app() -> FastAPI:
    """Create the FastAPI app with all routes."""
    app = FastAPI(title="Grove", lifespan=lifespan)
    app.include_router(chat_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Say that the server is up."""
        return {"status": "ok"}

    return app
