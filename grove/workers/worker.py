"""Grove's background worker: scheduled jobs that run without the owner asking (Arq + Redis).

- Every minute: tasks that are due now. A plain reminder is sent as "⏰ Reminder: ..."; a
  scheduled action ("send me a joke at 5:19") is carried out by Grove's agent and the result
  is sent.
- Every morning: a short brief of what is due today.

It runs as its own process next to the server: uv run grove-worker
Messages it sends are also saved to the owner's Telegram conversation, so a reply like "done"
or "move it to tomorrow" has the context.
"""

import asyncio
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from arq.connections import RedisSettings
from arq.cron import cron
from arq.worker import Worker
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.runner import Checkpointer, open_checkpointer
from grove.api.app import build_services as build_chat_services
from grove.api.chat import ChatService, load_identity
from grove.bots.telegram import TelegramNotifier
from grove.core.config import Clock, Settings, create_clock, load_environment, load_settings
from grove.core.database import (
    Channel,
    MessageRole,
    Task,
    check_database_connection,
    create_database_engine,
    create_session_factory,
)
from grove.core.logging import configure_logging, get_logger
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile, about_me_for_prompt
from grove.memory.tasks import TaskService, format_reminder, format_task
from grove.models.config import TaskType, load_models_config
from grove.models.providers import build_default_registry
from grove.models.router import ChatTurn, ModelRouter

logger = get_logger(__name__)

# Windows has no Unix signals for Arq to listen to; Ctrl+C still stops the worker there.
HANDLE_SIGNALS = sys.platform != "win32"
SERVICES_KEY = "services"
BRIEF_INSTRUCTIONS = """Write your owner's good-morning message for today, as Grove.
Greet them, then say what is due today and what is overdue (with times), using only the task
list below; if nothing is due, say so in a line. Suggest one thing to focus on first. Keep it
short: at most 6 lines, warm, plain sentences, no headings.

It is now {now}.

{about_owner}

Open tasks:
{tasks}"""
BRIEF_REQUEST = "Write my morning brief."
# Saved in the chat as the owner's message, so the history shows why Grove spoke up.
SCHEDULED_ACTION_PROMPT = "[Scheduled action, set up by me earlier, due now] {instruction}"
ACTION_FAILED_TEXT = "⚠️ I couldn't do a scheduled job: {title}. Please ask me again."
NO_TASKS = "(none)"
NOW_FORMAT = "%A, %d %B %Y, %I:%M %p"


class WorkerServices(BaseModel):
    """Everything the jobs need, created once when the worker starts."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    clock: Clock
    # The same chat service as the server, to carry out scheduled actions with tools.
    chat_service: ChatService
    task_service: TaskService
    conversation_store: ConversationStore
    model_router: ModelRouter
    user_file: UserFile
    identity_path: Path
    # None when Telegram is not set up; the jobs then only log what they would have sent.
    notifier: TelegramNotifier | None


async def build_services(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    checkpointer: Checkpointer,
) -> WorkerServices:
    """Create the services the jobs use."""
    clock = create_clock(settings)
    notifier = None
    if settings.telegram_bot_token is not None and settings.telegram_owner_id is not None:
        notifier = TelegramNotifier(
            settings.telegram_bot_token.get_secret_value(), settings.telegram_owner_id
        )
    chat_service, _, task_service = await build_chat_services(
        settings, session_factory, checkpointer
    )
    return WorkerServices(
        clock=clock,
        chat_service=chat_service,
        task_service=task_service,
        conversation_store=ConversationStore(session_factory),
        model_router=ModelRouter(
            load_models_config(settings.models_config_path),
            build_default_registry(),
            load_environment(),
        ),
        user_file=UserFile(settings.grove_data_path),
        identity_path=settings.identity_path,
        notifier=notifier,
    )


async def deliver(services: WorkerServices, text: str, kind: str) -> None:
    """Send a message to the owner and add it to their Telegram conversation."""
    if services.notifier is None:
        logger.warning("worker_message_not_sent", kind=kind, reason="Telegram is not set up")
        return
    await services.notifier.send(text)
    store = services.conversation_store
    owner = await store.get_or_create_owner()
    conversation = await store.latest_conversation(owner.id, Channel.TELEGRAM)
    if conversation is None:
        conversation = await store.start_conversation(owner.id, Channel.TELEGRAM)
    await store.add_message(conversation.id, MessageRole.ASSISTANT, text)
    logger.info("worker_message_sent", kind=kind, chars=len(text))


async def send_due_reminders(ctx: dict[str, Any]) -> None:
    """Handle every task that is due now (each one only once): remind, or do the action."""
    services: WorkerServices = ctx[SERVICES_KEY]
    due_tasks = await services.task_service.claim_due_reminders()
    # Debug only: this runs every minute, and an empty check is not news.
    logger.debug("reminders_checked", due=len(due_tasks))
    # Each task on its own: one failing action must not stop the others.
    results = await asyncio.gather(
        *(handle_due_task(services, task) for task in due_tasks), return_exceptions=True
    )
    for task, result in zip(due_tasks, results, strict=True):
        if isinstance(result, Exception):
            logger.error("due_task_failed", task_id=task.id, error=repr(result))
            await deliver(services, ACTION_FAILED_TEXT.format(title=task.title), kind="failure")


async def handle_due_task(services: WorkerServices, task: Task) -> None:
    """Send a plain reminder, or carry out a scheduled action and send its result."""
    if task.instruction is None:
        logger.info("reminder_due", task_id=task.id)
        await deliver(services, format_reminder(task), kind="reminder")
        return
    await run_scheduled_action(services, task)


async def run_scheduled_action(services: WorkerServices, task: Task) -> None:
    """Run the instruction through Grove's agent, as a message in the owner's chat."""
    if services.notifier is None:
        logger.warning("scheduled_action_skipped", task_id=task.id, reason="Telegram is not set up")
        return
    logger.info("scheduled_action_due", task_id=task.id)
    chat_service = services.chat_service
    conversation_id = await chat_service.continue_latest_conversation(Channel.TELEGRAM)
    prompt = SCHEDULED_ACTION_PROMPT.format(instruction=task.instruction)
    reply = await chat_service.reply(conversation_id, prompt)
    await services.notifier.send_reply(reply)
    # It was a job for Grove, not a to-do for the owner, so it is done once it has run.
    await services.task_service.complete_task(task.user_id, task.id)
    # Memory extraction runs in the background; let it finish before the job ends.
    await chat_service.wait_for_background_tasks()
    logger.info("scheduled_action_done", task_id=task.id, approvals=len(reply.approvals))


async def send_morning_brief(ctx: dict[str, Any]) -> None:
    """Send the owner a short good-morning message with what is due today."""
    services: WorkerServices = ctx[SERVICES_KEY]
    owner = await services.conversation_store.get_or_create_owner()
    tasks = await services.task_service.open_tasks(owner.id)
    turns = await brief_turns(services, tasks)
    pieces = [text async for text in services.model_router.stream_reply(TaskType.CHAT, turns)]
    await deliver(services, "".join(pieces), kind="morning_brief")


async def brief_turns(services: WorkerServices, tasks: list[Task]) -> list[ChatTurn]:
    """The prompt for the morning brief: Grove's persona, the owner, and their tasks."""
    identity = await load_identity(services.identity_path)
    about_owner = about_me_for_prompt(await services.user_file.load()) or ""
    task_lines = [f"- {format_task(task, services.clock)}" for task in tasks]
    instructions = BRIEF_INSTRUCTIONS.format(
        now=services.clock.now().strftime(NOW_FORMAT),
        about_owner=about_owner,
        tasks="\n".join(task_lines) or NO_TASKS,
    )
    return [
        ChatTurn(role=MessageRole.SYSTEM, content=f"{identity}\n\n{instructions}"),
        ChatTurn(role=MessageRole.USER, content=BRIEF_REQUEST),
    ]


def scheduled_jobs(settings: Settings) -> list[Any]:
    """The cron jobs: reminders every minute, and the morning brief if it is turned on."""
    jobs = [cron(send_due_reminders, name="reminders")]  # second=0 of every minute
    if settings.morning_brief_enabled:
        jobs.append(
            cron(
                send_morning_brief,
                name="morning_brief",
                hour=settings.morning_brief_hour,
                minute=0,
            )
        )
    return jobs


async def run_worker() -> None:
    """Start the services and run the scheduled jobs until stopped."""
    settings = load_settings()
    configure_logging(settings.log_level, settings.app_env)
    engine = create_database_engine(settings.database_url)
    await check_database_connection(engine)
    try:
        # Shared with the server, so an approval asked here can be answered there.
        async with open_checkpointer(settings.checkpointer_database_url) as checkpointer:
            services = await build_services(settings, create_session_factory(engine), checkpointer)
            await run_jobs(settings, services)
    finally:
        await engine.dispose()


async def run_jobs(settings: Settings, services: WorkerServices) -> None:
    """Run the scheduled jobs until the worker is stopped."""
    # Created here, inside the running loop: Arq's Worker takes the current loop when created.
    worker = Worker(
        cron_jobs=scheduled_jobs(settings),
        redis_settings=RedisSettings(host=settings.redis_host, port=settings.redis_port),
        ctx={SERVICES_KEY: services},
        # Cron times ("8:00") are the owner's local time, not the server's.
        timezone=ZoneInfo(settings.timezone),
        handle_signals=HANDLE_SIGNALS,
    )
    logger.info(
        "worker_started",
        timezone=settings.timezone,
        morning_brief_hour=settings.morning_brief_hour if settings.morning_brief_enabled else None,
        telegram=services.notifier is not None,
    )
    await worker.async_run()


def run() -> None:
    """Start Grove's background worker: `uv run grove-worker`."""
    # The same selector loop as the server, for the same Windows reason (psycopg).
    asyncio.run(run_worker(), loop_factory=asyncio.SelectorEventLoop)
