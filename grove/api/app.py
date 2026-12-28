"""The FastAPI app: builds Grove's services at startup and serves the API.

Run it with: uv run grove
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from grove.agent.approvals import AlwaysAllowedFile, ApprovalStore
from grove.agent.runner import AgentRunner, Checkpointer, open_checkpointer
from grove.api.auth import (
    LoginLimiter,
    PasswordChecker,
    SecurityHeadersMiddleware,
    SessionStore,
    WebSecurity,
)
from grove.api.chat import ChatService, PlannerContext, chat_router, load_identity
from grove.api.hooks import EventInbox, HideHookTokens, hooks_router
from grove.api.web import WebServices, public_router
from grove.api.web import router as web_router
from grove.api.web_views import AppearanceFile
from grove.bots.telegram import TelegramBot, TelegramNotifier
from grove.core.config import Clock, Settings, create_clock, load_environment, load_settings
from grove.core.database import (
    check_database_connection,
    create_database_engine,
    create_session_factory,
)
from grove.core.health import (
    HealthChecker,
    WorkerHeartbeat,
    WorkerWatchdog,
    create_redis_client,
)
from grove.core.logging import configure_logging, get_logger
from grove.learning.skills import SkillLibrary
from grove.memory.conversations import ConversationStore
from grove.memory.extraction import MemoryExtractor
from grove.memory.preferences import UserFile
from grove.memory.schedules import ScheduleService
from grove.memory.service import MemoryService
from grove.memory.todos import TodoService
from grove.models.config import load_models_config
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from grove.models.tracing import Tracer, create_tracer
from grove.tools.builtin.basic import build_basic_tools, build_profile_tool
from grove.tools.builtin.browser import BrowserClient, build_browser_tools
from grove.tools.builtin.notes import NotesFile, build_notes_tools
from grove.tools.builtin.planner import FirstLook, build_schedule_tools, build_todo_tools
from grove.tools.builtin.web import build_web_tools
from grove.tools.changes import WATCHABLE_APPS, connected_apps
from grove.tools.mcp.connectors import (
    CONNECTOR_FOLDER_NAME,
    ConnectorHub,
    load_connectors_config,
)
from grove.tools.registry import TRIGGER_RUN_PREFIX, Tool, ToolOutbox, ToolRegistry
from grove.tools.selection import ToolSelector, build_find_tools_tool, build_load_tools_tool
from grove.tools.watching import (
    INBOX_FOLDER,
    PAGE_TOOL,
    SEARCH_TOOL,
    AppReadError,
    Look,
    Watch,
    make_reader,
)

logger = get_logger(__name__)

APP_IMPORT_PATH = "grove.api.app:create_app"
# psycopg (used by LangGraph's checkpointer) refuses Windows' default ProactorEventLoop, so
# uvicorn is told to build the selector loop, which is already the default on Linux and macOS.
LOOP_FACTORY_IMPORT_PATH = "asyncio:SelectorEventLoop"
# The built web app (`npm run build` in web/), served at / when it exists.
WEB_DIST_PATH = Path("web/dist")
INDEX_FILE = "index.html"
API_PATH_PREFIX = "/api/"
WRONG_EVENT_LOOP_MESSAGE = (
    "Grove needs the selector event loop on Windows. Start it with `uv run grove`, "
    "not with the uvicorn command."
)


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
        connector_hub = await exit_stack.enter_async_context(create_connector_hub(settings))
        services = await build_services(
            settings, create_session_factory(engine), checkpointer, connector_hub.tools()
        )
        app.state.chat_service = services.chat
        redis = create_redis_client(settings.redis_host, settings.redis_port)
        exit_stack.push_async_callback(redis.aclose)
        start_health_checks(app, settings, engine, redis, exit_stack)
        app.state.event_inbox = EventInbox(services.schedules, redis)
        app.state.web_security = build_web_security(settings, redis)
        app.state.web_services = build_web_services(
            settings, services, connector_hub, app.state.health_checker
        )
        telegram_bot = build_telegram_bot(settings, services)
        if telegram_bot is not None:
            await telegram_bot.start()
        logger.info("grove_started", environment=settings.app_env)
        yield
        if telegram_bot is not None:
            await telegram_bot.stop()
        # Let running extractions finish, so nothing learned from the last messages is lost.
        await services.chat.wait_for_background_tasks()
        services.tracer.flush()
    await engine.dispose()


class GroveServices(BaseModel):
    """The services shared by the API, the Telegram bot, and the worker."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    chat: ChatService
    memory: MemoryService
    todos: TodoService
    schedules: ScheduleService
    conversations: ConversationStore
    approvals: ApprovalStore
    user_file: UserFile
    skills: SkillLibrary
    clock: Clock
    # Every tool Grove may use; the worker also reads the calendar through it for the brief.
    tool_registry: ToolRegistry
    # Sends agent runs to Langfuse when its keys are set; otherwise does nothing.
    tracer: Tracer
    # Write tools the owner chose "Always allow" for (grove_data/always_allowed.json).
    always_allowed: AlwaysAllowedFile


async def build_services(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: Checkpointer,
    connector_tools: Sequence[Tool] = (),
) -> GroveServices:
    """Create the chat service and the memory, to-do, and schedule services it shares."""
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
    todo_service = TodoService(session_factory, clock)
    schedule_service = ScheduleService(session_factory, clock)
    # Pictures tools make for the owner (screenshots), delivered with Grove's replies.
    tool_outbox = ToolOutbox()
    tool_registry = build_tool_registry(
        session_factory, clock, settings, tool_outbox, connector_tools, user_file
    )
    tracer = create_tracer(settings)
    # Tools the owner chose "Always allow" for; they run without an approval card.
    always_allowed = AlwaysAllowedFile(settings.grove_data_path)
    agent_runner = AgentRunner(model_router, tool_registry, checkpointer, tracer, always_allowed)
    conversation_store = ConversationStore(session_factory)
    skills = SkillLibrary(settings.grove_data_path, model_router)
    approval_store = ApprovalStore(session_factory, clock)
    chat_service = ChatService(
        conversation_store,
        agent_runner,
        approval_store,
        tool_outbox,
        memory_service,
        PlannerContext(todo_service, schedule_service, tool_registry),
        MemoryExtractor(model_router, memory_service),
        settings.identity_path,
        clock,
        always_allowed,
        skills,
    )
    return GroveServices(
        chat=chat_service,
        memory=memory_service,
        todos=todo_service,
        schedules=schedule_service,
        conversations=conversation_store,
        approvals=approval_store,
        user_file=user_file,
        skills=skills,
        clock=clock,
        tool_registry=tool_registry,
        tracer=tracer,
        always_allowed=always_allowed,
    )


def build_tool_registry(
    session_factory: async_sessionmaker[AsyncSession],
    clock: Clock,
    settings: Settings,
    tool_outbox: ToolOutbox,
    connector_tools: Sequence[Tool] = (),
    user_file: UserFile | None = None,
) -> ToolRegistry:
    """Create the registry with every tool Grove's agent may use, connectors' tools too."""
    registry = ToolRegistry(session_factory)
    conversation_store = ConversationStore(session_factory)

    async def owner_id() -> int:
        """The owner's user ID, for tools that save the owner's data."""
        return (await conversation_store.get_or_create_owner()).id

    tools = [
        *build_basic_tools(clock),
        build_profile_tool(user_file or UserFile(settings.grove_data_path)),
        *build_todo_tools(TodoService(session_factory, clock), owner_id),
        *build_schedule_tools(
            ScheduleService(session_factory, clock),
            owner_id,
            # Grove's own web tools are always there, so pages can always be watched.
            connected_apps({PAGE_TOOL, SEARCH_TOOL, *(tool.name for tool in connector_tools)}),
            make_first_look(registry, clock, settings),
            registry.find,
        ),
        *build_web_tools(settings.search_region, settings.browser_service_url),
        *build_notes_tools(NotesFile(settings.grove_data_path, clock)),
        *build_browser_tools(
            BrowserClient(settings.browser_service_url, settings.signed_in_sites), tool_outbox
        ),
        *connector_tools,
    ]
    for tool in tools:
        registry.register(tool)
    # Let the model add an app's tools, or find single tools of big apps, when the
    # per-message choice missed them.
    selector = ToolSelector(tools)
    registry.register(build_load_tools_tool(selector))
    registry.register(build_find_tools_tool(selector))
    return registry


def make_first_look(registry: ToolRegistry, clock: Clock, settings: Settings) -> FirstLook:
    """A function that tries out a new trigger, so one that can't work is refused right away."""

    async def first_look(app: str, target: str | None, arguments: dict[str, object] | None) -> Look:
        """Look once at what a new trigger will watch."""
        tool = registry.find(target or "")
        if app == "other" and (tool is None or tool.connector is None):
            raise AppReadError(f"no connected app has a tool named {target!r}")
        now = clock.now()
        watch = Watch(
            target=target,
            arguments=arguments,
            starts_at=now,
            until=now,
            inbox=settings.grove_data_path / INBOX_FOLDER,
        )
        read = make_reader(registry, f"{TRIGGER_RUN_PREFIX}new")
        return await WATCHABLE_APPS[app].look(read, watch)

    return first_look


def create_connector_hub(settings: Settings) -> ConnectorHub:
    """Grove's MCP client for the connectors in config/connectors.yaml (plan/connectors.md)."""
    return ConnectorHub(
        load_connectors_config(settings.connectors_config_path),
        load_environment(),
        settings.grove_data_path / CONNECTOR_FOLDER_NAME,
    )


def start_health_checks(
    app: FastAPI, settings: Settings, engine: AsyncEngine, redis: Redis, exit_stack: AsyncExitStack
) -> None:
    """Set up /health and the watchdog that alerts the owner when the worker stops."""
    heartbeat = WorkerHeartbeat(redis, create_clock(settings))
    app.state.health_checker = HealthChecker(engine, redis, heartbeat)
    watchdog_task = start_watchdog(settings, heartbeat)
    if watchdog_task is not None:
        exit_stack.callback(watchdog_task.cancel)


def build_web_security(settings: Settings, redis: Redis) -> WebSecurity:
    """The web app's password check, sessions and login limit (see auth.py)."""
    sessions = SessionStore(
        redis,
        max_age=timedelta(days=settings.web_session_days),
        idle_timeout=timedelta(hours=settings.web_session_idle_hours),
    )
    return WebSecurity(
        sessions,
        PasswordChecker(settings.web_password_hash),
        LoginLimiter(redis),
        settings.web_secure_cookies,
        settings.allowed_web_origins,
    )


def build_web_services(
    settings: Settings,
    services: GroveServices,
    connector_hub: ConnectorHub,
    health_checker: HealthChecker,
) -> WebServices:
    """The services behind the web app's pages."""
    return WebServices(
        chat=services.chat,
        conversations=services.conversations,
        approvals=services.approvals,
        todos=services.todos,
        schedules=services.schedules,
        memory=services.memory,
        user_file=services.user_file,
        skills=services.skills,
        appearance=AppearanceFile(settings.grove_data_path),
        always_allowed=services.always_allowed,
        tool_registry=services.tool_registry,
        connectors_config=load_connectors_config(settings.connectors_config_path),
        connector_hub=connector_hub,
        health_checker=health_checker,
        clock=services.clock,
    )


def start_watchdog(settings: Settings, heartbeat: WorkerHeartbeat) -> asyncio.Task | None:
    """Start watching the worker, if there is a Telegram chat to send alerts to."""
    if settings.telegram_bot_token is None or settings.telegram_owner_id is None:
        logger.info("worker_watchdog_disabled", reason="Telegram is not set up")
        return None
    notifier = TelegramNotifier(
        settings.telegram_bot_token.get_secret_value(), settings.telegram_owner_id
    )
    watchdog = WorkerWatchdog(heartbeat, notifier.send_alert)
    return asyncio.create_task(watchdog.run_forever())


def build_telegram_bot(settings: Settings, services: GroveServices) -> TelegramBot | None:
    """Create the Telegram bot, or return None when no bot token is set."""
    if settings.telegram_bot_token is None:
        logger.info("telegram_bot_disabled", reason="TELEGRAM_BOT_TOKEN is not set")
        return None
    token = settings.telegram_bot_token.get_secret_value()
    return TelegramBot(
        token,
        settings.telegram_owner_id,
        services.chat,
        services.memory,
        services.todos,
        services.schedules,
        BrowserClient(settings.browser_service_url, settings.signed_in_sites),
        settings.browser_viewer_url,
    )


class SinglePageApp(StaticFiles):
    """Serves the built web app; any unknown page path gets index.html (the app routes it)."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        """The file asked for, or index.html for app pages like /chat/12."""
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            # Unknown API paths stay a real 404 instead of turning into the app's page.
            # (Checked on the URL path: `path` here uses the system's separators.)
            is_api = str(scope["path"]).startswith(API_PATH_PREFIX)
            if error.status_code != status.HTTP_404_NOT_FOUND or is_api:
                raise
            return await super().get_response(INDEX_FILE, scope)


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
    # No /docs pages: their scripts come from a CDN (blocked by our security policy), and
    # they would map out the whole API for anyone who can reach the server.
    app = FastAPI(title="Grove", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(chat_router)
    app.include_router(public_router)
    app.include_router(web_router)
    app.include_router(hooks_router)

    @app.get("/health")
    async def health(request: Request) -> JSONResponse:
        """Report the database, Redis, and worker; 503 if the server can't do its job."""
        report = await request.app.state.health_checker.check()
        # 503 "service unavailable": Docker's health check and uptime monitors see it as down.
        status_code = status.HTTP_200_OK if report.healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        body = {"status": "ok" if report.healthy else "unhealthy", **report.model_dump()}
        return JSONResponse(body, status_code=status_code)

    # Added last, so every route above wins over the web app's files.
    if WEB_DIST_PATH.is_dir():
        app.mount("/", SinglePageApp(directory=WEB_DIST_PATH, html=True), name="web")
    return app


def run() -> None:
    """Start Grove's server: `uv run grove`."""
    settings = load_settings()
    logging.getLogger("uvicorn.access").addFilter(HideHookTokens())
    uvicorn.run(
        APP_IMPORT_PATH,
        factory=True,
        host=settings.api_host,
        port=settings.api_port,
        loop=LOOP_FACTORY_IMPORT_PATH,
    )
