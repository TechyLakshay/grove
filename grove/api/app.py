"""The FastAPI app: builds Grove's services at startup and serves the API.

Run it with: uv run uvicorn grove.api.app:create_app --factory
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from grove.api.chat import ChatService, chat_router
from grove.core.config import load_environment, load_settings
from grove.core.database import create_database_engine, create_session_factory
from grove.core.logging import configure_logging, get_logger
from grove.memory.conversations import ConversationStore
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
    conversation_store = ConversationStore(create_session_factory(engine))
    app.state.chat_service = ChatService(conversation_store, model_router)
    logger.info("grove_started", environment=settings.app_env)
    yield
    await engine.dispose()


def create_app() -> FastAPI:
    """Create the FastAPI app with all routes."""
    app = FastAPI(title="Grove", lifespan=lifespan)
    app.include_router(chat_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Say that the server is up."""
        return {"status": "ok"}

    return app
