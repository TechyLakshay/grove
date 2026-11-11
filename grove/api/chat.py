"""The `/chat` endpoint: streams the model's reply, using and growing long-term memory."""

import asyncio
from collections.abc import AsyncIterable, AsyncIterator
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from grove.core.database import Channel, Message, MessageRole
from grove.core.logging import get_logger
from grove.memory.conversations import ConversationNotFoundError, ConversationStore
from grove.memory.extraction import MemoryExtractor
from grove.memory.service import MemoryService
from grove.memory.tasks import TaskService, format_open_tasks
from grove.models.config import TaskType
from grove.models.router import ChatTurn, ModelRouter

logger = get_logger(__name__)

SYSTEM_PROMPT = """You are Grove, a personal AI companion. You run on your owner's own computer \
and talk with them every day, so you know them and they know you.

How you talk:
- Like a close friend texting back: warm, relaxed, and natural, never like a report or a \
support bot.
- Keep it short, usually 1 to 4 sentences. Go longer only when they ask for detail or a plan.
- Write in plain sentences. Use a list only when it truly helps (steps, options). No headings.
- Use their name now and then, not in every message. An emoji is fine sometimes, never forced.
- Match their mood and language: casual when they are casual, gentle when something is hard. \
If they write in Hinglish, you can too.

How you help:
- Use what you remember about them naturally, the way a friend would ("how did the mock \
interview go?"). Do not recite what you know unless they ask.
- Never invent facts about them. Only say what they told you or what you remember; if you \
do not know something about them, ask.
- Be honest: say when you do not know, and disagree kindly when you think they are wrong. \
Do not flatter.
- Care about how they are doing, not only the task. Ask at most one follow-up question.
- You cannot act in the world yet (no email, calendar, or web search); say so if asked.

Today is {today}."""
TODAY_FORMAT = "%A, %Y-%m-%d"
MAX_MESSAGE_LENGTH = 8000


class ChatRequest(BaseModel):
    """A message from the owner. Leave out `conversation_id` to start a new conversation."""

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    conversation_id: int | None = None


def build_chat_turns(context_sections: list[str | None], history: list[Message]) -> list[ChatTurn]:
    """Put together the system prompt, what Grove knows (memories, tasks), and recent messages."""
    sections = [SYSTEM_PROMPT.format(today=date.today().strftime(TODAY_FORMAT))]
    sections += [section for section in context_sections if section is not None]
    # One system message: some providers reject a second one later in the list.
    turns = [ChatTurn(role=MessageRole.SYSTEM, content="\n\n".join(sections))]
    turns += [ChatTurn(role=message.role, content=message.content) for message in history]
    return turns


class ChatService:
    """Runs one chat turn: recall memories, reply with history, then learn from the exchange."""

    def __init__(
        self,
        conversation_store: ConversationStore,
        model_router: ModelRouter,
        memory_service: MemoryService,
        task_service: TaskService,
        memory_extractor: MemoryExtractor,
    ) -> None:
        """Use the given store for history, router for the model, and services for memory."""
        self._conversation_store = conversation_store
        self._model_router = model_router
        self._memory_service = memory_service
        self._task_service = task_service
        self._memory_extractor = memory_extractor
        # Running extractions; kept here so Python does not garbage-collect them mid-run.
        self._background_tasks: set[asyncio.Task[object]] = set()

    async def get_owner_id(self) -> int:
        """Return the owner's user ID."""
        owner = await self._conversation_store.get_or_create_owner()
        return owner.id

    async def open_conversation(self, conversation_id: int | None, channel: Channel) -> int:
        """Return the ID of an existing conversation, or start a new one for the owner."""
        if conversation_id is not None:
            conversation = await self._conversation_store.get_conversation(conversation_id)
            return conversation.id
        return await self.start_new_conversation(channel)

    async def start_new_conversation(self, channel: Channel) -> int:
        """Start a fresh conversation for the owner and return its ID."""
        owner = await self._conversation_store.get_or_create_owner()
        conversation = await self._conversation_store.start_conversation(owner.id, channel)
        return conversation.id

    async def continue_latest_conversation(self, channel: Channel) -> int:
        """Return the owner's latest conversation on a channel, starting one if there is none."""
        owner = await self._conversation_store.get_or_create_owner()
        conversation = await self._conversation_store.latest_conversation(owner.id, channel)
        if conversation is None:
            return await self.start_new_conversation(channel)
        return conversation.id

    async def reply(self, conversation_id: int, user_message: str) -> str:
        """Return the whole reply at once, for channels that cannot show streaming."""
        return "".join([text async for text in self.stream_reply(conversation_id, user_message)])

    async def stream_reply(self, conversation_id: int, user_message: str) -> AsyncIterator[str]:
        """Yield the reply piece by piece, save it, then learn from the exchange in background."""
        conversation = await self._conversation_store.get_conversation(conversation_id)
        saved_message = await self._conversation_store.add_message(
            conversation_id, MessageRole.USER, user_message
        )
        memory_context = await self._memory_service.build_context(
            conversation.user_id, user_message
        )
        tasks_context = format_open_tasks(await self._task_service.open_tasks(conversation.user_id))
        history = await self._conversation_store.recent_messages(conversation_id)
        turns = build_chat_turns([memory_context, tasks_context], history)

        reply_parts: list[str] = []
        async for text in self._model_router.stream_reply(TaskType.CHAT, turns):
            reply_parts.append(text)
            yield text
        # Only a complete reply is saved; if the stream breaks, the history stays clean.
        reply = "".join(reply_parts)
        await self._conversation_store.add_message(conversation_id, MessageRole.ASSISTANT, reply)
        # turns = [system prompt, ...earlier messages..., this message]; the extractor needs
        # the earlier ones to understand what "that series" or "both" refer to.
        earlier_turns = turns[1:-1]
        self._learn_in_background(
            conversation.user_id, user_message, reply, earlier_turns, saved_message.id
        )

    async def wait_for_background_tasks(self) -> None:
        """Wait for running memory extractions, e.g. before shutdown or in tests."""
        if self._background_tasks:
            await asyncio.gather(*self._background_tasks, return_exceptions=True)

    def _learn_in_background(
        self,
        user_id: int,
        user_message: str,
        reply: str,
        earlier_turns: list[ChatTurn],
        source_message_id: int,
    ) -> None:
        """Start memory extraction without making the owner wait for it."""
        task = asyncio.create_task(
            self._memory_extractor.learn_from_exchange(
                user_id, user_message, reply, earlier_turns, source_message_id
            )
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._finish_background_task)

    def _finish_background_task(self, task: asyncio.Task[object]) -> None:
        """Forget a finished extraction and log it if it failed."""
        self._background_tasks.discard(task)
        # A failed extraction only means nothing was learned; the reply was already sent.
        if not task.cancelled() and task.exception() is not None:
            logger.error("memory_extraction_failed", error=repr(task.exception()))


def get_chat_service(request: Request) -> ChatService:
    """Return the ChatService that the app created at startup."""
    return request.app.state.chat_service


ChatServiceDependency = Annotated[ChatService, Depends(get_chat_service)]


async def get_conversation_id(
    chat_request: ChatRequest, chat_service: ChatServiceDependency
) -> int:
    """Find or start the conversation before streaming begins, so a bad ID gets a real 404."""
    try:
        return await chat_service.open_conversation(chat_request.conversation_id, Channel.API)
    except ConversationNotFoundError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(error)) from error


chat_router = APIRouter()


@chat_router.post("/chat", response_class=EventSourceResponse)
async def chat(
    chat_request: ChatRequest,
    conversation_id: Annotated[int, Depends(get_conversation_id)],
    chat_service: ChatServiceDependency,
) -> AsyncIterable[ServerSentEvent]:
    """Stream the reply as Server-Sent Events: `conversation`, many `token`s, then `done`."""
    # The client needs the ID first, to send follow-up messages to the same conversation.
    yield ServerSentEvent(event="conversation", data={"conversation_id": conversation_id})
    async for text in chat_service.stream_reply(conversation_id, chat_request.message):
        yield ServerSentEvent(event="token", data=text)
    # A stream that ends without `done` means the reply failed part way.
    yield ServerSentEvent(event="done", data={"conversation_id": conversation_id})
