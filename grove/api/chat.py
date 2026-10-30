"""The `/chat` endpoint: streams the model's reply and saves the conversation."""

from collections.abc import AsyncIterable, AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field

from grove.core.database import Channel, MessageRole
from grove.memory.conversations import ConversationNotFoundError, ConversationStore
from grove.models.config import TaskType
from grove.models.router import ChatTurn, ModelRouter

SYSTEM_PROMPT = (
    "You are Grove, a personal AI assistant for your owner. "
    "Answer clearly and briefly. If you do not know something, say so."
)
MAX_MESSAGE_LENGTH = 8000


class ChatRequest(BaseModel):
    """A message from the owner. Leave out `conversation_id` to start a new conversation."""

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)
    conversation_id: int | None = None


class ChatService:
    """Runs one chat turn: save the message, ask the model with history, save the reply."""

    def __init__(self, conversation_store: ConversationStore, model_router: ModelRouter) -> None:
        """Use the given store for history and router for the model."""
        self._conversation_store = conversation_store
        self._model_router = model_router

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
        """Yield the reply piece by piece, then save it once it is complete."""
        await self._conversation_store.add_message(conversation_id, MessageRole.USER, user_message)
        history = await self._conversation_store.recent_messages(conversation_id)
        turns = [ChatTurn(role=MessageRole.SYSTEM, content=SYSTEM_PROMPT)]
        turns += [ChatTurn(role=message.role, content=message.content) for message in history]

        reply_parts: list[str] = []
        async for text in self._model_router.stream_reply(TaskType.CHAT, turns):
            reply_parts.append(text)
            yield text
        # Only a complete reply is saved; if the stream breaks, the history stays clean.
        reply = "".join(reply_parts)
        await self._conversation_store.add_message(conversation_id, MessageRole.ASSISTANT, reply)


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
