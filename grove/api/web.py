"""The web app's API (`/api/...`): login, chat, and read/act endpoints for every page.

Each route is a thin layer over a service Grove already has. Every route except the login
ones needs a signed-in session, and every changing request must come from Grove's own page
(see auth.py). Answers use the models in web_views.py, which list exactly what may go out.
"""

import asyncio
from collections.abc import AsyncIterable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field

from grove.agent.approvals import AlwaysAllowedFile, ApprovalNotPendingError, ApprovalStore
from grove.api.auth import (
    SESSION_COOKIE,
    TOO_MANY_TRIES,
    WRONG_PASSWORD,
    PasswordNotSetError,
    WebSecurityDependency,
    check_same_site,
    require_session,
)
from grove.api.chat import ChatRequest, ChatService, DecisionRequest, reply_event
from grove.api.hooks import HOOK_PATH
from grove.api.web_views import (
    ActivityView,
    AllowedToolView,
    Appearance,
    AppearanceFile,
    ApprovalView,
    BellView,
    ConnectorView,
    ConversationView,
    HealthView,
    MemoryView,
    MessageView,
    PreferenceView,
    ProfileView,
    ReadNotificationsRequest,
    ScheduleView,
    SessionView,
    SkillView,
    TodayView,
    TodoView,
    ToolView,
    WebhookAddressView,
    activity_view,
    allowed_tool_view,
    approval_view,
    conversation_view,
    memory_view,
    message_view,
    notification_view,
    schedule_view,
    todo_view,
)
from grove.core.config import Clock
from grove.core.database import Approval, Channel, ToolAccess, Vote
from grove.core.health import HealthChecker
from grove.core.logging import get_logger
from grove.learning.skills import SkillLibrary
from grove.memory.conversations import ConversationNotFoundError, ConversationStore
from grove.memory.extraction import MAX_FACT_LENGTH
from grove.memory.preferences import PreferenceProfile, UserFile
from grove.memory.schedules import ScheduleService
from grove.memory.service import MemoryService
from grove.memory.todos import TodoService
from grove.tools.mcp.connectors import ConnectorHub, ConnectorsConfig
from grove.tools.registry import ToolRegistry

logger = get_logger(__name__)

MESSAGE_PAGE_LIMIT = 200
UPCOMING_LIMIT = 5
# Room for the owner's own text and an answer to every setup question.
MAX_ABOUT_LENGTH = 8000
MEMORY_PAGE_LIMIT = 500
MAX_TODO_TITLE_LENGTH = 200
TODO_NOT_FOUND = "There is no open to-do with that number."
SCHEDULE_NOT_FOUND = "There is no active schedule with that number."
MEMORY_NOT_FOUND = "There is no memory with that number."
CONVERSATION_NOT_FOUND = "There is no conversation with that number."


class WebServices(BaseModel):
    """The services the web routes use, created once at startup."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    chat: ChatService
    conversations: ConversationStore
    approvals: ApprovalStore
    todos: TodoService
    schedules: ScheduleService
    memory: MemoryService
    user_file: UserFile
    skills: SkillLibrary
    appearance: AppearanceFile
    always_allowed: AlwaysAllowedFile
    tool_registry: ToolRegistry
    connectors_config: ConnectorsConfig
    connector_hub: ConnectorHub
    health_checker: HealthChecker
    clock: Clock


def get_web_services(request: Request) -> WebServices:
    """The web services, created at startup."""
    return request.app.state.web_services


Services = Annotated[WebServices, Depends(get_web_services)]


class LoginRequest(BaseModel):
    """The owner's password."""

    password: str = Field(min_length=1, max_length=1024)


class TodoRequest(BaseModel):
    """A new to-do typed by the owner."""

    title: str = Field(min_length=1, max_length=MAX_TODO_TITLE_LENGTH)
    due_text: str | None = Field(default=None, max_length=100)


class VoteRequest(BaseModel):
    """The owner's 👍 or 👎."""

    vote: Vote


class QuietRequest(BaseModel):
    """Whether the owner wants silence on a check-in's topic."""

    quiet: bool


class MemoryRequest(BaseModel):
    """What to change about a memory; left out means keep it."""

    content: str | None = Field(default=None, min_length=1, max_length=MAX_FACT_LENGTH)
    pinned: bool | None = None


class ProfileRequest(BaseModel):
    """The owner's new "About me" text."""

    about: str = Field(max_length=MAX_ABOUT_LENGTH)


# Login routes: no session needed (yet), but still only from Grove's own page.
public_router = APIRouter(prefix="/api", dependencies=[Depends(check_same_site)])
# Everything else: a signed-in session, and changing requests only from Grove's own page.
router = APIRouter(prefix="/api", dependencies=[Depends(check_same_site), Depends(require_session)])


@public_router.get("/session")
async def session(request: Request, security: WebSecurityDependency) -> SessionView:
    """Whether this browser is signed in, and whether a password has been set."""
    token = request.cookies.get(SESSION_COOKIE)
    signed_in = bool(token) and await security.sessions.is_valid(token or "")
    return SessionView(authenticated=signed_in, password_set=security.passwords.is_set)


@public_router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(login_request: LoginRequest, security: WebSecurityDependency) -> Response:
    """Check the password and start a session in an HttpOnly cookie."""
    if await security.limiter.is_blocked():
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=TOO_MANY_TRIES)
    try:
        # Argon2 is slow on purpose; checking in a thread keeps the server responsive.
        right = await asyncio.to_thread(security.passwords.matches, login_request.password)
    except PasswordNotSetError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from error
    if not right:
        await security.limiter.record_failure()
        logger.warning("web_login_failed")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=WRONG_PASSWORD)
    await security.limiter.reset()
    token = await security.sessions.create()
    logger.info("web_login")
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(security.sessions.max_age.total_seconds()),
        httponly=True,
        samesite="strict",
        secure=security.secure_cookies,
        path="/",
    )
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, security: WebSecurityDependency) -> Response:
    """End this browser's session."""
    await security.sessions.end(request.cookies.get(SESSION_COOKIE, ""))
    return signed_out_response()


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(security: WebSecurityDependency) -> Response:
    """End every session on every device."""
    await security.sessions.end_all()
    logger.info("web_logout_everywhere")
    return signed_out_response()


def signed_out_response() -> Response:
    """An empty answer that also removes the session cookie."""
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    return response


@router.get("/appearance")
async def get_appearance(services: Services) -> Appearance:
    """The assistant's name, character and colour."""
    return await services.appearance.load()


@router.put("/appearance")
async def put_appearance(appearance: Appearance, services: Services) -> Appearance:
    """Save a new name, character and colour."""
    return await services.appearance.save(appearance)


@router.get("/today")
async def today(services: Services) -> TodayView:
    """Home: to-dos due, actions waiting, and what is coming up."""
    owner_id = await services.chat.get_owner_id()
    open_todos = await services.todos.open_todos(owner_id)
    todo_views = [todo_view(todo, services.clock) for todo in open_todos]
    today_date = services.clock.now().date().isoformat()
    due = [todo for todo in todo_views if todo.overdue or todo.due_on == today_date]
    upcoming = (await services.schedules.active(owner_id))[:UPCOMING_LIMIT]
    last_runs = await services.schedules.last_runs([schedule.id for schedule in upcoming])
    return TodayView(
        now=services.clock.now(),
        appearance=await services.appearance.load(),
        todos_due=due,
        open_todo_count=len(open_todos),
        pending_approvals=[approval_view(a) for a in await services.approvals.latest(True)],
        upcoming=[schedule_view(s, last_runs.get(s.id)) for s in upcoming],
    )


@router.get("/notifications")
async def notifications(services: Services) -> BellView:
    """What Grove told the owner unasked, newest first; the page asks every few seconds."""
    owner_id = await services.chat.get_owner_id()
    latest, unread = await services.conversations.latest_notifications(owner_id)
    return BellView(
        unread=unread,
        items=[notification_view(notification) for notification in latest],
        worker_running=await services.health_checker.is_worker_running(),
    )


@router.post("/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_notifications(seen: ReadNotificationsRequest, services: Services) -> None:
    """Mark the notifications the owner has seen as read."""
    owner_id = await services.chat.get_owner_id()
    await services.conversations.mark_notifications_read(owner_id, seen.up_to_id)


@router.get("/conversations")
async def conversations(services: Services) -> list[ConversationView]:
    """The owner's conversations, newest first."""
    owner_id = await services.chat.get_owner_id()
    rows = await services.conversations.latest_conversations(owner_id)
    return [conversation_view(conversation, first) for conversation, first in rows]


class DeletedView(BaseModel):
    """How many things were deleted."""

    deleted: int


@router.delete("/conversations")
async def delete_all_conversations(services: Services) -> DeletedView:
    """Delete every conversation (memories and to-dos learned from them are kept)."""
    return DeletedView(deleted=await services.chat.delete_conversations(None))


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: int, services: Services) -> None:
    """Delete one conversation and its messages."""
    if await services.chat.delete_conversations(conversation_id) == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CONVERSATION_NOT_FOUND)


@router.get("/conversations/{conversation_id}/messages")
async def conversation_messages(conversation_id: int, services: Services) -> list[MessageView]:
    """One conversation's messages, oldest first."""
    owner_id = await services.chat.get_owner_id()
    try:
        conversation = await services.conversations.get_conversation(conversation_id)
    except ConversationNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CONVERSATION_NOT_FOUND) from error
    if conversation.user_id != owner_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CONVERSATION_NOT_FOUND)
    messages = await services.conversations.recent_messages(conversation_id, MESSAGE_PAGE_LIMIT)
    votes = await services.conversations.votes(conversation_id)
    quiet = await services.conversations.quiet_choices(conversation_id)
    return [message_view(item, votes.get(item.id), quiet.get(item.id)) for item in messages]


@router.put("/messages/{message_id}/vote", status_code=status.HTTP_204_NO_CONTENT)
async def vote_on_message(message_id: int, request: VoteRequest, services: Services) -> None:
    """Save the owner's 👍 or 👎 on one of Grove's replies."""
    if not await services.chat.save_vote(message_id, request.vote):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No reply with that number.")


@router.put("/messages/{message_id}/quiet", status_code=status.HTTP_204_NO_CONTENT)
async def quiet_topic(message_id: int, request: QuietRequest, services: Services) -> None:
    """Silence the topic of a check-in, or allow it again."""
    if not await services.chat.set_quiet(message_id, request.quiet):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No check-in with that number.")


async def web_conversation_id(chat_request: ChatRequest, services: Services) -> int:
    """Find or start the conversation before streaming, so a bad ID gets a real 404."""
    try:
        return await services.chat.open_conversation(chat_request.conversation_id, Channel.WEB)
    except ConversationNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CONVERSATION_NOT_FOUND) from error


@router.post("/chat", response_class=EventSourceResponse)
async def chat(
    chat_request: ChatRequest,
    conversation_id: Annotated[int, Depends(web_conversation_id)],
    services: Services,
) -> AsyncIterable[ServerSentEvent]:
    """Stream Grove's reply.

    Events: `conversation`, `token`s, `saved`, `attachment`s, `approval`s, `done`.
    """
    yield ServerSentEvent(event="conversation", data={"conversation_id": conversation_id})
    pieces = services.chat.stream_reply(
        conversation_id, chat_request.message, chat_request.auto_approve
    )
    async for piece in pieces:
        yield reply_event(piece)
    yield ServerSentEvent(event="done", data={"conversation_id": conversation_id})


@router.get("/approvals")
async def approvals(
    services: Services,
    status_filter: Annotated[Literal["pending", "decided"], Query(alias="status")],
) -> list[ApprovalView]:
    """Actions waiting for the owner, or past decisions."""
    found = await services.approvals.latest(pending=status_filter == "pending")
    return [approval_view(approval) for approval in found]


async def decided_approval(
    approval_id: int, decision: DecisionRequest, services: Services
) -> Approval:
    """Record the decision before streaming, so a late or repeated one gets a 409."""
    try:
        return await services.chat.decide(approval_id, decision.approved, decision.always)
    except ApprovalNotPendingError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(error)) from error


@router.post("/approvals/{approval_id}", response_class=EventSourceResponse)
async def decide(
    approval: Annotated[Approval, Depends(decided_approval)], services: Services
) -> AsyncIterable[ServerSentEvent]:
    """Approve or reject an action, then stream the rest of Grove's reply."""
    async for piece in services.chat.stream_after(approval):
        yield reply_event(piece)
    yield ServerSentEvent(event="done", data={"conversation_id": approval.conversation_id})


@router.get("/always-allowed")
async def always_allowed_tools(services: Services) -> list[AllowedToolView]:
    """The tools that run without asking, because the owner chose "Always allow"."""
    names = sorted(await services.always_allowed.tool_names())
    return [allowed_tool_view(name) for name in names]


@router.delete("/always-allowed/{tool_name}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_always_allowed(tool_name: str, services: Services) -> None:
    """Ask for approval again before this tool runs."""
    await services.always_allowed.revoke(tool_name)
    logger.info("always_allowed_revoked", tool=tool_name)


@router.get("/todos")
async def todos(
    services: Services, status_filter: Annotated[Literal["open", "closed"], Query(alias="status")]
) -> list[TodoView]:
    """Open to-dos (soonest due first), or done and dropped ones."""
    owner_id = await services.chat.get_owner_id()
    if status_filter == "open":
        found = await services.todos.open_todos(owner_id)
    else:
        found = await services.todos.closed_todos(owner_id)
    return [todo_view(todo, services.clock) for todo in found]


@router.post("/todos", status_code=status.HTTP_201_CREATED)
async def add_todo(todo_request: TodoRequest, services: Services) -> TodoView:
    """Add a to-do the owner typed."""
    owner_id = await services.chat.get_owner_id()
    todo = await services.todos.add(owner_id, todo_request.title.strip(), todo_request.due_text)
    return todo_view(todo, services.clock)


@router.post("/todos/{todo_id}/{action}")
async def close_todo(todo_id: int, action: Literal["done", "drop"], services: Services) -> TodoView:
    """Mark a to-do done, or drop it."""
    owner_id = await services.chat.get_owner_id()
    if action == "done":
        todo = await services.todos.complete(owner_id, todo_id)
    else:
        todo = await services.todos.drop(owner_id, todo_id)
    if todo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, TODO_NOT_FOUND)
    return todo_view(todo, services.clock)


@router.get("/schedules")
async def schedules(services: Services) -> list[ScheduleView]:
    """The active and paused schedules, soonest first, with their last run."""
    owner_id = await services.chat.get_owner_id()
    active = await services.schedules.active(owner_id, include_paused=True)
    last_runs = await services.schedules.last_runs([schedule.id for schedule in active])
    return [schedule_view(schedule, last_runs.get(schedule.id)) for schedule in active]


@router.get("/schedules/{schedule_id}/address")
async def webhook_address(schedule_id: int, services: Services) -> WebhookAddressView:
    """The secret address of a webhook trigger; only shown here, never to the model."""
    owner_id = await services.chat.get_owner_id()
    token = await services.schedules.hook_token(owner_id, schedule_id)
    if token is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SCHEDULE_NOT_FOUND)
    return WebhookAddressView(path=f"{HOOK_PATH}{token}")


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_schedule(schedule_id: int, services: Services) -> None:
    """Cancel a schedule (it will not fire again)."""
    owner_id = await services.chat.get_owner_id()
    if await services.schedules.cancel(owner_id, schedule_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SCHEDULE_NOT_FOUND)


@router.get("/activity")
async def activity(
    services: Services,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    before_id: Annotated[int | None, Query(ge=1)] = None,
) -> list[ActivityView]:
    """What Grove did, newest first, without tool arguments or output."""
    entries = await services.tool_registry.recent_calls(limit, before_id)
    return [activity_view(entry) for entry in entries]


@router.get("/memories")
async def memories(services: Services) -> list[MemoryView]:
    """What Grove remembers, newest first."""
    owner_id = await services.chat.get_owner_id()
    found = await services.memory.recent_memories(owner_id, MEMORY_PAGE_LIMIT)
    chats = await services.memory.source_conversations(found)
    return [memory_view(memory, chats.get(memory.id)) for memory in found]


@router.patch("/memories/{memory_id}")
async def change_memory(memory_id: int, request: MemoryRequest, services: Services) -> MemoryView:
    """Correct a memory's text, or pin it."""
    owner_id = await services.chat.get_owner_id()
    memory = await services.memory.update_memory(
        owner_id, memory_id, request.content, request.pinned
    )
    if memory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMORY_NOT_FOUND)
    chats = await services.memory.source_conversations([memory])
    return memory_view(memory, chats.get(memory.id))


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_memory(memory_id: int, services: Services) -> None:
    """Forget one memory for good."""
    owner_id = await services.chat.get_owner_id()
    if not await services.memory.forget_memory(owner_id, memory_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, MEMORY_NOT_FOUND)


@router.get("/skills")
async def skills(services: Services) -> list[SkillView]:
    """The recipes Grove wrote down for tasks the owner liked."""
    return [
        SkillView(id=skill.slug, name=skill.name, when=skill.when_to_use, steps=skill.steps)
        for skill in await services.skills.all()
    ]


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(skill_id: str, services: Services) -> None:
    """Delete one recipe."""
    if not await services.skills.delete(skill_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There is no skill with that name.")


@router.get("/profile")
async def profile(services: Services) -> ProfileView:
    """The owner's "About me" text and the preferences Grove learned."""
    return profile_view(await services.user_file.load())


@router.put("/profile")
async def put_profile(profile_request: ProfileRequest, services: Services) -> ProfileView:
    """Save the owner's new "About me" text (learned preferences are kept)."""
    return profile_view(await services.user_file.set_about_me(profile_request.about))


def profile_view(loaded: PreferenceProfile) -> ProfileView:
    """The profile as the API shows it."""
    return ProfileView(
        about=loaded.about_me,
        preferences=[PreferenceView(key=p.key, value=p.value) for p in loaded.current],
    )


@router.get("/connectors")
async def connectors(services: Services) -> list[ConnectorView]:
    """Each connector in config/connectors.yaml: connected, failed or switched off."""
    states = services.connector_hub.states()
    tools = services.connector_hub.tools()
    views = []
    for name, config in services.connectors_config.connectors.items():
        prefix = f"{name}_"
        connector_tools = [
            ToolView(name=tool.name.removeprefix(prefix), read_only=tool.access == ToolAccess.READ)
            for tool in tools
            if tool.name.startswith(prefix)
        ]
        state = str(states[name]) if config.enabled and name in states else "disabled"
        views.append(
            ConnectorView(
                name=name, description=config.description, state=state, tools=connector_tools
            )
        )
    return views


@router.get("/health")
async def health(services: Services) -> HealthView:
    """The database, Redis and the background worker."""
    report = await services.health_checker.check()
    return HealthView(
        status="ok" if report.healthy else "unhealthy",
        database=str(report.database),
        redis=str(report.redis),
        worker=str(report.worker),
    )
