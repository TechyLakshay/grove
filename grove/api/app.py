"""The FastAPI app: builds Grove's services at startup and serves the API.

Run it with: uv run grove
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import uvicorn
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.approvals import ApprovalStore
from grove.agent.runner import AgentRunner, Checkpointer, open_checkpointer
from grove.api.chat import ChatService, chat_router, load_identity
from grove.bots.telegram import TelegramBot
from grove.core.config import Clock, Settings, create_clock, load_environment, load_settings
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
from grove.tools.builtin.basic import build_basic_tools
from grove.tools.builtin.browser import BrowserClient, build_browser_tools
from grove.tools.builtin.notes import NotesFile, build_notes_tools
from grove.tools.builtin.reminders import build_reminder_tools
from grove.tools.builtin.web import build_web_tools
from grove.tools.registry import ToolOutbox, ToolRegistry

logger = get_logger(__name__)

APP_IMPORT_PATH = "grove.api.app:create_app"
# psycopg (used by LangGraph's checkpointer) refuses Windows' default ProactorEventLoop, so
# uvicorn is told to build the selector loop, which is already the default on Linux and macOS.
LOOP_FACTORY_IMPORT_PATH = "asyncio:SelectorEventLoop"
WRONG_EVENT_LOOP_MESSAGE = (
    "Grove needs the selector event loop on Windows. Start it with `uv run grove`, "
    "not with the uvicorn command."
)
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create the services once at startup and close connections at shutdown."""
    check_event_loop()
    settings = load_settings()
    configure_logging(settings.log_level, settings.app_env)
    engine = create_database_engine(settings.database_url)
    await check_database_connection(engine)
    # Read once now, so a missing identity file stops startup instead of the first message.
    await load_identity(settings.identity_path)
    async with AsyncExitStack() as exit_stack:
        checkpointer = await exit_stack.enter_async_context(
            open_checkpointer(settings.checkpointer_database_url)
        )
        services = await build_services(settings, create_session_factory(engine), checkpointer)
        chat_service, memory_service, task_service = services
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


async def build_services(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: Checkpointer,
) -> tuple[ChatService, MemoryService, TaskService]:
    """Create the chat service and the memory and task services it shares with the bot."""
    model_router = ModelRouter(
        load_models_config(settings.models_config_path),
        build_default_registry(),
        load_environment(),
    )
    clock = create_clock(settings)
    user_file = UserFile(settings.grove_data_path)
    # Gives a new owner a user.md to fill in, and moves an old preferences.md into it.
    await user_file.create_if_missing()
    memory_service = MemoryService(session_factory, model_router, user_file, clock)
    task_service = TaskService(session_factory, clock)
    # Pictures tools make for the owner (screenshots), delivered with Grove's replies.
    tool_outbox = ToolOutbox()
    agent_runner = AgentRunner(
        model_router,
        build_tool_registry(session_factory, clock, settings, tool_outbox),
        checkpointer,
    )
    chat_service = ChatService(
        ConversationStore(session_factory),
        agent_runner,
        ApprovalStore(session_factory, clock),
        tool_outbox,
        memory_service,
        task_service,
        MemoryExtractor(model_router, memory_service, task_service),
        settings.identity_path,
        clock,
    )
    return chat_service, memory_service, task_service


def build_tool_registry(
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    settings: Settings,
    tool_outbox: ToolOutbox,
) -> ToolRegistry:
    """Create the registry with every tool Grove's agent may use."""
    registry = ToolRegistry(session_factory)
    conversation_store = ConversationStore(session_factory)

    async def owner_id() -> int:
        """The owner's user ID, for tools that save the owner's data."""
        return (await conversation_store.get_or_create_owner()).id

    tools = [
        *build_basic_tools(clock),
        *build_reminder_tools(TaskService(session_factory, clock), owner_id),
        *build_web_tools(settings.search_region, settings.browser_service_url),
        *build_notes_tools(NotesFile(settings.grove_data_path, clock)),
        *build_browser_tools(
            BrowserClient(settings.browser_service_url, settings.signed_in_sites), tool_outbox
        ),
    ]
    for tool in tools:
        registry.register(tool)
    return registry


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
        token,
        settings.telegram_owner_id,
        chat_service,
        memory_service,
        task_service,
        BrowserClient(settings.browser_service_url, settings.signed_in_sites),
        settings.browser_viewer_url,
    )


class WrongEventLoopError(Exception):
    """Grove was started on an event loop the checkpointer's database driver cannot use."""


def check_event_loop() -> None:
    """Stop with a clear message instead of psycopg's error when started the wrong way."""
    # ProactorEventLoop only exists on Windows.
    proactor_loop = getattr(asyncio, "ProactorEventLoop", None)
    if proactor_loop is not None and isinstance(asyncio.get_running_loop(), proactor_loop):
        raise WrongEventLoopError(WRONG_EVENT_LOOP_MESSAGE)


def create_app() -> FastAPI:
    """Create the FastAPI app with all routes."""
    app = FastAPI(title="Grove", lifespan=lifespan)
    app.include_router(chat_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Say that the server is up."""
        return {"status": "ok"}

    return app


def run() -> None:
    """Start Grove's server: `uv run grove`."""
    uvicorn.run(
        APP_IMPORT_PATH,
        factory=True,
        host=DEFAULT_HOST,
        port=DEFAULT_PORT,
        loop=LOOP_FACTORY_IMPORT_PATH,
    )
