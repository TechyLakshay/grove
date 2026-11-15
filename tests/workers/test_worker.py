"""Tests for the background worker's jobs, with a fake Telegram sender and a scripted model."""

from datetime import timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.api.chat import ChatReply
from grove.core.database import Channel, MessageRole, Task, TaskStatus
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile
from grove.memory.tasks import TaskService
from grove.models import router as router_module
from grove.models.config import ModelChoice, ModelsConfig, TaskType
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from grove.workers.worker import (
    SERVICES_KEY,
    WorkerServices,
    send_due_reminders,
    send_morning_brief,
)
from tests.api.test_approvals_flow import make_chat_service
from tests.fakes import TEST_CLOCK, TEST_NOW, ScriptedChatModel, tool_call

FAKE_ENVIRONMENT = {"GROQ_API_KEY": "fake-groq-key", "OPENAI_API_KEY": "fake-openai-key"}
PROJECT_IDENTITY_FILE = Path(__file__).parents[2] / "config" / "identity.md"


class FakeNotifier:
    """Records what the worker would have sent on Telegram."""

    def __init__(self) -> None:
        """Nothing sent yet."""
        self.sent: list[str] = []
        self.replies: list[ChatReply] = []

    async def send(self, text: str) -> None:
        """Record the message."""
        self.sent.append(text)

    async def send_reply(self, reply: ChatReply) -> None:
        """Record the whole reply."""
        self.replies.append(reply)


def make_services(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    model_replies: list[AIMessage],
) -> tuple[WorkerServices, FakeNotifier, ScriptedChatModel]:
    """Worker services on the test database, with fakes for Telegram and the model."""
    chat_service = make_chat_service(model_replies, database_session_factory, tmp_path, monkeypatch)
    # Patched after make_chat_service: models are built on first use, so both routers get it.
    model = ScriptedChatModel(replies=model_replies)
    monkeypatch.setattr(router_module, "init_chat_model", lambda *_, **__: model)
    chat = ModelChoice(provider="groq", model="fake-chat")
    models_config = ModelsConfig(
        tasks={
            TaskType.CHAT: chat,
            TaskType.PLANNING: chat,
            TaskType.EXTRACTION: chat,
            TaskType.EMBEDDING: ModelChoice(provider="openai", model="fake-embedding"),
        }
    )
    notifier = FakeNotifier()
    # model_construct skips type checks, so the fake notifier can stand in.
    services = WorkerServices.model_construct(
        clock=TEST_CLOCK,
        chat_service=chat_service,
        task_service=TaskService(database_session_factory, TEST_CLOCK),
        conversation_store=ConversationStore(database_session_factory),
        model_router=ModelRouter(models_config, build_default_registry(), FAKE_ENVIRONMENT),
        user_file=UserFile(tmp_path),
        identity_path=PROJECT_IDENTITY_FILE,
        notifier=notifier,
    )
    return services, notifier, model


async def saved_messages(
    services: WorkerServices, role: MessageRole = MessageRole.ASSISTANT
) -> list[str]:
    """What Grove (or, with role=USER, the owner) said in the owner's Telegram conversation."""
    store = services.conversation_store
    owner = await store.get_or_create_owner()
    conversation = await store.latest_conversation(owner.id, Channel.TELEGRAM)
    messages = await store.recent_messages(conversation.id)
    return [message.content for message in messages if message.role == role]


async def test_due_task_is_reminded_once_and_kept_in_the_chat(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A due task is sent once, and saved to the conversation so "done" has context."""
    services, notifier, _ = make_services(database_session_factory, tmp_path, monkeypatch, [])
    owner = await services.conversation_store.get_or_create_owner()
    task = await services.task_service.add_task(owner.id, "Go to the gym", due="tomorrow")
    async with database_session_factory() as session:
        (await session.get(Task, task.id)).due_at = TEST_NOW - timedelta(minutes=1)
        await session.commit()

    await send_due_reminders({SERVICES_KEY: services})
    await send_due_reminders({SERVICES_KEY: services})

    assert len(notifier.sent) == 1
    assert notifier.sent[0].startswith("⏰ Reminder: Go to the gym")
    assert await saved_messages(services) == notifier.sent


async def make_due(database_session_factory: async_sessionmaker[AsyncSession], task: Task) -> None:
    """Move a task's due time to a minute ago (tests cannot wait for real time to pass)."""
    async with database_session_factory() as session:
        (await session.get(Task, task.id)).due_at = TEST_NOW - timedelta(minutes=1)
        await session.commit()


async def test_scheduled_action_is_done_by_grove_and_the_result_sent(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At 5:19, "send me a joke at 5:19" sends the joke itself, not a reminder."""
    joke = "Why did the developer go broke? He used up all his cache."
    services, notifier, _ = make_services(
        database_session_factory, tmp_path, monkeypatch, [AIMessage(content=joke)]
    )
    owner = await services.conversation_store.get_or_create_owner()
    task = await services.task_service.add_task(
        owner.id, "Send a joke", due="tomorrow", instruction="Tell the owner a fresh joke."
    )
    await make_due(database_session_factory, task)

    await send_due_reminders({SERVICES_KEY: services})
    await send_due_reminders({SERVICES_KEY: services})

    assert [reply.text for reply in notifier.replies] == [joke]
    assert notifier.sent == []
    assert await saved_messages(services) == [joke]
    assert await saved_messages(services, MessageRole.USER) == [
        "[Scheduled action, set up by me earlier, due now] Tell the owner a fresh joke."
    ]
    async with database_session_factory() as session:
        assert (await session.get(Task, task.id)).status == TaskStatus.DONE


async def test_scheduled_write_action_still_asks_for_approval(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scheduled action that wants to save a note sends Approve/Reject, and saves nothing."""
    services, notifier, _ = make_services(
        database_session_factory,
        tmp_path,
        monkeypatch,
        [tool_call("save_note", {"text": "Water the plants"})],
    )
    owner = await services.conversation_store.get_or_create_owner()
    task = await services.task_service.add_task(
        owner.id, "Note", due="tomorrow", instruction="Save a note: water the plants."
    )
    await make_due(database_session_factory, task)

    await send_due_reminders({SERVICES_KEY: services})

    [reply] = notifier.replies
    assert len(reply.approvals) == 1
    assert not list(tmp_path.glob("notes*"))


async def test_morning_brief_lists_the_tasks_and_is_sent(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model gets the open tasks with their dates; its brief is sent and saved."""
    brief = "Good morning, Sir! Mirrors are due Saturday. Start with the gym."
    services, notifier, model = make_services(
        database_session_factory, tmp_path, monkeypatch, [AIMessage(content=brief)]
    )
    owner = await services.conversation_store.get_or_create_owner()
    await services.task_service.add_task(owner.id, "Buy dome mirrors", due="Saturday")

    await send_morning_brief({SERVICES_KEY: services})

    prompt = model.calls[0][0].content
    assert "Buy dome mirrors (due: Saturday = Sat 14 Nov)" in prompt
    assert notifier.sent == [brief]
    assert await saved_messages(services) == [brief]
