"""Tests for the web app's API: login and sessions, browser protections, and every page's data."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from argon2 import PasswordHasher
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from grove.agent.approvals import AlwaysAllowedFile, ApprovalStore
from grove.api import app as app_module
from grove.api.app import create_app
from grove.api.auth import (
    CSRF_HEADER,
    CSRF_VALUE,
    MAX_LOGIN_FAILURES,
    SESSION_COOKIE,
    LoginLimiter,
    PasswordChecker,
    SessionStore,
    WebSecurity,
)
from grove.api.chat import ChatService
from grove.api.tool_text import action_card, app_for_tool
from grove.api.web import WebServices
from grove.api.web_views import AppearanceFile
from grove.core.database import (
    EMBEDDING_DIMENSIONS,
    Approval,
    AuditLogEntry,
    Channel,
    Memory,
    MemoryKind,
    Message,
    ToolAccess,
    ToolCallStatus,
    User,
)
from grove.core.health import HealthChecker, WorkerHeartbeat
from grove.learning.skills import SkillLibrary
from grove.memory.conversations import ConversationStore
from grove.memory.preferences import UserFile
from grove.memory.schedules import ScheduleService
from grove.memory.service import MemoryService
from grove.memory.todos import TodoService
from grove.models.providers import build_default_registry
from grove.models.router import ModelRouter
from grove.tools.mcp.connectors import (
    ConnectorConfig,
    ConnectorHub,
    ConnectorsConfig,
    ConnectorState,
    MCPTool,
)
from grove.tools.registry import Tool, ToolRegistry
from tests.api.test_chat_api import (  # noqa: F401 - pytest fixtures used by name below
    FAKE_ENVIRONMENT,
    chat_service,
    extractor,
    make_models_config,
)
from tests.fakes import TEST_CLOCK, FakeRedis

PASSWORD = "correct horse battery staple"
PASSWORD_HASH = PasswordHasher().hash(PASSWORD)
SAME_SITE = {CSRF_HEADER: CSRF_VALUE}
CONNECTORS = ConnectorsConfig(
    connectors={
        "calculator": ConnectorConfig(command="unused", read_only_tools=["calculate"]),
        "google": ConnectorConfig(command="unused", enabled=False, description="Your Google"),
    }
)
PROTECTED_ROUTES = [
    ("GET", "/api/today"),
    ("GET", "/api/appearance"),
    ("PUT", "/api/appearance"),
    ("GET", "/api/conversations"),
    ("GET", "/api/conversations/1/messages"),
    ("DELETE", "/api/conversations/1"),
    ("DELETE", "/api/conversations"),
    ("POST", "/api/chat"),
    ("GET", "/api/approvals?status=pending"),
    ("POST", "/api/approvals/1"),
    ("GET", "/api/todos?status=open"),
    ("POST", "/api/todos"),
    ("POST", "/api/todos/1/done"),
    ("GET", "/api/schedules"),
    ("GET", "/api/notifications"),
    ("POST", "/api/notifications/read"),
    ("GET", "/api/schedules/1/address"),
    ("DELETE", "/api/schedules/1"),
    ("GET", "/api/activity"),
    ("GET", "/api/memories"),
    ("PATCH", "/api/memories/1"),
    ("GET", "/api/skills"),
    ("DELETE", "/api/skills/weekly-email"),
    ("PUT", "/api/messages/1/quiet"),
    ("DELETE", "/api/memories/1"),
    ("GET", "/api/profile"),
    ("PUT", "/api/profile"),
    ("GET", "/api/connectors"),
    ("GET", "/api/health"),
    ("PUT", "/api/messages/1/vote"),
    ("POST", "/api/logout"),
    ("POST", "/api/logout-all"),
]
READ_ROUTES = [path for method, path in PROTECTED_ROUTES if method == "GET" and "/1/" not in path]


class ConnectedCalculatorHub(ConnectorHub):
    """A hub that reports the calculator as connected, without starting its server."""

    def __init__(self) -> None:
        """Start with no live connections."""
        super().__init__(ConnectorsConfig(), {})

    def states(self) -> dict[str, ConnectorState]:
        """Only the calculator was connected."""
        return {"calculator": ConnectorState.CONNECTED}

    def tools(self) -> list[Tool]:
        """The calculator's one tool, wrapped as the real hub wraps it."""
        calculate = MCPTool(name="calculate", input_schema={"type": "object"})
        return [self._wrap("calculator", CONNECTORS.connectors["calculator"], calculate)]


@pytest.fixture
def redis() -> FakeRedis:
    """A fake Redis for sessions, the login limit and the health check."""
    return FakeRedis()


@pytest.fixture
async def web_client(
    chat_service: ChatService,  # noqa: F811 - the fixture imported above
    database_session_factory: async_sessionmaker[AsyncSession],
    redis: FakeRedis,
    test_database_url: str,
    tmp_path: Path,
) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client for the app with the web services wired to the test database."""
    app = create_app()
    engine = create_async_engine(test_database_url)
    factory = database_session_factory
    model_router = ModelRouter(make_models_config(), build_default_registry(), FAKE_ENVIRONMENT)
    app.state.web_security = WebSecurity(
        SessionStore(redis, max_age=timedelta(days=7), idle_timeout=timedelta(hours=12)),
        PasswordChecker(SecretStr(PASSWORD_HASH)),
        LoginLimiter(redis),
        secure_cookies=False,
        allowed_origins={"https://my-pc.tail1234.ts.net"},
    )
    app.state.web_services = WebServices(
        chat=chat_service,
        conversations=ConversationStore(factory),
        approvals=ApprovalStore(factory, TEST_CLOCK),
        todos=TodoService(factory, TEST_CLOCK),
        schedules=ScheduleService(factory, TEST_CLOCK),
        memory=MemoryService(factory, model_router, UserFile(tmp_path), TEST_CLOCK),
        user_file=UserFile(tmp_path),
        skills=SkillLibrary(tmp_path, model_router),
        appearance=AppearanceFile(tmp_path),
        always_allowed=AlwaysAllowedFile(tmp_path),
        tool_registry=ToolRegistry(factory),
        connectors_config=CONNECTORS,
        connector_hub=ConnectedCalculatorHub(),
        health_checker=HealthChecker(engine, redis, WorkerHeartbeat(redis, TEST_CLOCK)),
        clock=TEST_CLOCK,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await engine.dispose()


async def sign_in(client: httpx.AsyncClient) -> httpx.Response:
    """Log in with the right password from Grove's own page."""
    return await client.post("/api/login", json={"password": PASSWORD}, headers=SAME_SITE)


def stream_events(body: str) -> list[tuple[str, object]]:
    """Turn a Server-Sent Events body into (event name, decoded data) pairs."""
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def test_every_page_route_refuses_a_browser_that_is_not_signed_in(
    web_client: httpx.AsyncClient,
) -> None:
    """No session cookie: 401 everywhere except the login routes."""
    for method, path in PROTECTED_ROUTES:
        response = await web_client.request(method, path, headers=SAME_SITE, json={})
        assert response.status_code == 401, (method, path)
    session = await web_client.get("/api/session")
    assert session.json() == {"authenticated": False, "password_set": True}


async def test_requests_from_other_websites_are_refused(web_client: httpx.AsyncClient) -> None:
    """Without the custom header, or from another origin, changing requests never run."""
    no_header = await web_client.post("/api/login", json={"password": PASSWORD})
    other_origin = await web_client.post(
        "/api/login",
        json={"password": PASSWORD},
        headers={**SAME_SITE, "Origin": "https://evil.example"},
    )
    cross_site = await web_client.post(
        "/api/login",
        json={"password": PASSWORD},
        headers={**SAME_SITE, "Sec-Fetch-Site": "cross-site"},
    )

    assert [no_header.status_code, other_origin.status_code, cross_site.status_code] == [403] * 3
    assert SESSION_COOKIE not in web_client.cookies


async def test_an_allowed_address_like_tailscale_can_sign_in(
    web_client: httpx.AsyncClient,
) -> None:
    """Opened through Tailscale, the page's origin differs from the server's, and is allowed."""
    allowed = await web_client.post(
        "/api/login",
        json={"password": PASSWORD},
        headers={**SAME_SITE, "Origin": "https://my-pc.tail1234.ts.net"},
    )

    assert allowed.status_code == 204


async def test_login_sets_a_private_cookie_and_redis_never_holds_the_token(
    web_client: httpx.AsyncClient, redis: FakeRedis
) -> None:
    """HttpOnly, SameSite=Strict cookie; Redis keeps only the token's fingerprint."""
    response = await sign_in(web_client)

    assert response.status_code == 204
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = web_client.cookies[SESSION_COOKIE]
    assert all(token not in key and token not in value for key, value in redis.values.items())
    assert (await web_client.get("/api/session")).json()["authenticated"] is True


async def test_too_many_wrong_passwords_block_logins_for_a_while(
    web_client: httpx.AsyncClient,
) -> None:
    """After the limit, even the right password is refused (429)."""
    for _ in range(MAX_LOGIN_FAILURES):
        wrong = await web_client.post("/api/login", json={"password": "nope"}, headers=SAME_SITE)
        assert wrong.status_code == 401

    blocked = await sign_in(web_client)

    assert blocked.status_code == 429
    assert "15 minutes" in blocked.json()["detail"]


async def test_sign_out_and_sign_out_everywhere_end_sessions(
    web_client: httpx.AsyncClient,
) -> None:
    """A signed-out cookie no longer works; "everywhere" ends other sessions too."""
    await sign_in(web_client)
    first_token = web_client.cookies[SESSION_COOKIE]
    await web_client.post("/api/logout", headers=SAME_SITE)
    web_client.cookies.clear()
    web_client.cookies.set(SESSION_COOKIE, first_token)
    assert (await web_client.get("/api/today")).status_code == 401

    web_client.cookies.clear()
    await sign_in(web_client)
    other_token = web_client.cookies[SESSION_COOKIE]
    await web_client.post("/api/logout-all", headers=SAME_SITE)
    web_client.cookies.clear()
    web_client.cookies.set(SESSION_COOKIE, other_token)
    assert (await web_client.get("/api/today")).status_code == 401


async def test_answers_carry_strict_security_headers(web_client: httpx.AsyncClient) -> None:
    """Only our own scripts, no framing, no sniffing; API answers are never cached."""
    response = await web_client.get("/api/session")

    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


async def test_no_secret_ever_appears_in_any_answer(
    web_client: httpx.AsyncClient,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """API keys, the password hash, the session token and tool data stay on the server."""
    async with database_session_factory() as session:
        session.add(
            AuditLogEntry(
                run_id="chat-1",
                tool_name="google_gmail_send",
                access=ToolAccess.WRITE,
                arguments={"body": "PRIVATE-EMAIL-TEXT"},
                output="PRIVATE-TOOL-OUTPUT",
                status=ToolCallStatus.OK,
                duration_ms=12,
            )
        )
        await session.commit()
    await sign_in(web_client)
    token = web_client.cookies[SESSION_COOKIE]
    secrets = [*FAKE_ENVIRONMENT.values(), PASSWORD, PASSWORD_HASH, token]
    secrets += ["PRIVATE-EMAIL-TEXT", "PRIVATE-TOOL-OUTPUT"]

    for path in READ_ROUTES:
        response = await web_client.get(path)
        assert response.status_code == 200, path
        for secret in secrets:
            assert secret not in response.text, (path, secret)
    activity = (await web_client.get("/api/activity")).json()
    assert activity[0]["app"] == "Gmail" and activity[0]["action"] == "send"


async def test_chatting_on_the_web_streams_and_lists_the_conversation(
    web_client: httpx.AsyncClient,
) -> None:
    """A web chat streams like /chat, then shows up with its title and messages."""
    await sign_in(web_client)

    response = await web_client.post(
        "/api/chat", json={"message": "hello from the web"}, headers=SAME_SITE
    )
    events = stream_events(response.text)
    conversation_id = events[0][1]["conversation_id"]
    listed = (await web_client.get("/api/conversations")).json()
    messages = (await web_client.get(f"/api/conversations/{conversation_id}/messages")).json()

    assert [events[0][0], events[-1][0]] == ["conversation", "done"]
    assert listed[0] == {**listed[0], "id": conversation_id, "channel": "web"}
    assert listed[0]["title"] == "hello from the web"
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert (await web_client.get("/api/conversations/999999/messages")).status_code == 404


async def test_a_reply_can_be_voted_on_and_the_vote_changed(web_client: httpx.AsyncClient) -> None:
    """The stream names the saved reply; the last vote counts, and only replies take votes."""
    await sign_in(web_client)
    answer = await web_client.post("/api/chat", json={"message": "hello"}, headers=SAME_SITE)
    events = dict(stream_events(answer.text))
    reply_id = events["saved"]["message_id"]
    path = f"/api/conversations/{events['done']['conversation_id']}/messages"

    for vote in ("up", "down"):
        saved = await web_client.put(
            f"/api/messages/{reply_id}/vote", json={"vote": vote}, headers=SAME_SITE
        )
        assert saved.status_code == 204
    question, reply = (await web_client.get(path)).json()
    on_question = await web_client.put(
        f"/api/messages/{question['id']}/vote", json={"vote": "up"}, headers=SAME_SITE
    )

    assert (reply["id"], reply["vote"], question["vote"]) == (reply_id, "down", None)
    assert on_question.status_code == 404


async def test_chats_can_be_deleted_one_by_one_or_all_at_once(
    web_client: httpx.AsyncClient,
) -> None:
    """Deleting a chat removes it and its messages; "clear all" removes the rest."""
    await sign_in(web_client)
    ids = []
    for text in ("first chat", "second chat", "third chat"):
        response = await web_client.post("/api/chat", json={"message": text}, headers=SAME_SITE)
        ids.append(stream_events(response.text)[0][1]["conversation_id"])

    one = await web_client.delete(f"/api/conversations/{ids[0]}", headers=SAME_SITE)
    again = await web_client.delete(f"/api/conversations/{ids[0]}", headers=SAME_SITE)
    gone = await web_client.get(f"/api/conversations/{ids[0]}/messages")
    left = [item["id"] for item in (await web_client.get("/api/conversations")).json()]
    cleared = await web_client.request("DELETE", "/api/conversations", headers=SAME_SITE)

    assert one.status_code == 204 and again.status_code == 404 and gone.status_code == 404
    assert sorted(left) == sorted(ids[1:])
    assert cleared.json() == {"deleted": 2}
    assert (await web_client.get("/api/conversations")).json() == []


async def test_todos_can_be_added_listed_and_closed(web_client: httpx.AsyncClient) -> None:
    """A typed to-do gets a due label, closes, and moves to the closed list."""
    await sign_in(web_client)

    added = await web_client.post(
        "/api/todos", json={"title": "Renew passport", "due_text": "tomorrow"}, headers=SAME_SITE
    )
    todo = added.json()
    done = await web_client.post(f"/api/todos/{todo['id']}/done", headers=SAME_SITE)
    again = await web_client.post(f"/api/todos/{todo['id']}/drop", headers=SAME_SITE)
    closed = (await web_client.get("/api/todos?status=closed")).json()

    assert added.status_code == 201
    assert todo["due_on"] == "2026-11-13" and todo["overdue"] is False
    assert done.json()["status"] == "done"
    assert again.status_code == 404
    assert [item["id"] for item in closed] == [todo["id"]]


async def test_always_allowed_tools_are_listed_and_can_be_revoked(
    web_client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """Settings lists the tools that run without asking; removing one makes Grove ask again."""
    await sign_in(web_client)
    always_allowed = AlwaysAllowedFile(tmp_path)
    await always_allowed.allow("google_gmail_send")
    await always_allowed.allow("add_todo")

    listed = (await web_client.get("/api/always-allowed")).json()
    revoked = await web_client.delete("/api/always-allowed/google_gmail_send", headers=SAME_SITE)

    assert listed == [
        {"name": "add_todo", "app": "To-dos", "action": "add todo"},
        {"name": "google_gmail_send", "app": "Gmail", "action": "send"},
    ]
    assert revoked.status_code == 204
    assert await always_allowed.tool_names() == {"add_todo"}


async def test_appearance_and_profile_are_saved(web_client: httpx.AsyncClient) -> None:
    """The look and "About me" are saved; a bad colour is refused."""
    await sign_in(web_client)
    look = {"name": "Puck", "kind": "firefly", "color": "#D96BD6"}

    saved = await web_client.put("/api/appearance", json=look, headers=SAME_SITE)
    bad = await web_client.put(
        "/api/appearance", json={**look, "color": "red;}"}, headers=SAME_SITE
    )
    profile = await web_client.put(
        "/api/profile", json={"about": "Call me Sir."}, headers=SAME_SITE
    )

    assert saved.json() == look
    assert (await web_client.get("/api/appearance")).json() == look
    assert bad.status_code == 422
    assert profile.json()["about"] == "Call me Sir."
    assert (await web_client.get("/api/profile")).json()["about"] == "Call me Sir."


async def test_connectors_show_status_and_which_tools_only_read(
    web_client: httpx.AsyncClient,
) -> None:
    """Connected, switched off, and the read-only split, with no config or commands."""
    await sign_in(web_client)

    connectors = (await web_client.get("/api/connectors")).json()

    assert connectors == [
        {
            "name": "calculator",
            "description": "",
            "state": "connected",
            "tools": [{"name": "calculate", "read_only": True}],
        },
        {"name": "google", "description": "Your Google", "state": "disabled", "tools": []},
    ]


def test_tools_are_named_after_the_app_the_owner_knows() -> None:
    """Gmail, Google Calendar, To-dos, Schedules, or Grove for the rest."""
    assert app_for_tool("google_calendar_add_event") == "Google Calendar"
    assert app_for_tool("add_todo") == "To-dos"
    assert app_for_tool("set_reminder") == "Schedules"
    assert app_for_tool("save_note") == "Grove"


async def test_the_built_web_app_is_served_for_every_page_but_not_for_api_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/chat/5 gets index.html (the app routes it); an unknown /api path stays a 404."""
    (tmp_path / "index.html").write_text("<!doctype html><title>Grove</title>", encoding="utf-8")
    monkeypatch.setattr(app_module, "WEB_DIST_PATH", tmp_path)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        page = await client.get("/chat/5")
        unknown_api = await client.get("/api/nothing-here")

    assert page.status_code == 200 and "<title>Grove</title>" in page.text
    assert page.headers["x-frame-options"] == "DENY"
    assert unknown_api.status_code == 404
    assert "<title>" not in unknown_api.text


def test_a_scheduled_run_shows_as_a_label_not_as_something_the_owner_typed() -> None:
    """The internal "[Scheduled action…]" text becomes role "scheduled" and a clean title."""
    from grove.api.web_views import conversation_view, message_view
    from grove.core.database import Conversation, Message, MessageRole
    from grove.memory.schedules import SCHEDULED_ACTION_PREFIX

    text = f"{SCHEDULED_ACTION_PREFIX}Send the best thought of the day."
    message = Message(id=1, role=MessageRole.USER, content=text, created_at=TEST_CLOCK.now())
    conversation = Conversation(
        id=2, channel="web", auto_approve=False, updated_at=TEST_CLOCK.now()
    )

    view = message_view(message)

    assert (view.role, view.content) == ("scheduled", "Send the best thought of the day.")
    assert (
        conversation_view(conversation, text).title
        == "Scheduled: Send the best thought of the day."
    )


async def test_the_bell_counts_what_is_new_until_it_was_seen(
    web_client: httpx.AsyncClient, database_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """News that arrives while the bell is open stays unread, and outlives its chat."""
    store = ConversationStore(database_session_factory)
    owner = await store.get_or_create_owner()
    chat = await store.start_conversation(owner.id, Channel.WEB)
    await store.add_notification(chat.id, "first")
    await sign_in(web_client)
    seen = (await web_client.get("/api/notifications")).json()
    await store.add_notification(chat.id, "second")

    await web_client.post(
        "/api/notifications/read", json={"up_to_id": seen["items"][0]["id"]}, headers=SAME_SITE
    )
    await store.delete_conversations(owner.id, chat.id)
    now = (await web_client.get("/api/notifications")).json()

    assert (seen["unread"], seen["items"][0]["conversation_id"]) == (1, chat.id)
    assert now["unread"] == 1
    assert [(i["text"], i["is_read"], i["conversation_id"]) for i in now["items"]] == [
        ("second", False, None),
        ("first", True, None),
    ]
    # No worker beats in this test, and the page must say so.
    assert now["worker_running"] is False


async def test_a_memory_can_be_corrected_and_pinned_and_says_where_it_is_from(
    web_client: httpx.AsyncClient, database_session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The page links to the chat a memory was learned in; unknown numbers are a 404."""
    await sign_in(web_client)
    answer = await web_client.post("/api/chat", json={"message": "hello"}, headers=SAME_SITE)
    chat_id = dict(stream_events(answer.text))["done"]["conversation_id"]
    async with database_session_factory() as session:
        message = await session.scalar(select(Message).where(Message.conversation_id == chat_id))
        owner_id = await session.scalar(select(User.id))
        memory = Memory(
            user_id=owner_id,
            content="Owner drinks tea",
            embedding=[1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1),
            kind=MemoryKind.FACT,
            source_message_id=message.id,
        )
        session.add(memory)
        await session.commit()

    path = f"/api/memories/{memory.id}"
    change = {"content": "Owner drinks coffee", "pinned": True}
    changed = await web_client.patch(path, json=change, headers=SAME_SITE)
    unknown = await web_client.patch("/api/memories/9999", json=change, headers=SAME_SITE)

    [shown] = (await web_client.get("/api/memories")).json()
    assert shown == changed.json()
    assert (shown["content"], shown["pinned"], shown["conversation_id"]) == (
        "Owner drinks coffee",
        True,
        chat_id,
    )
    assert unknown.status_code == 404


async def test_skills_are_listed_and_deleted_but_no_other_file_can_be(
    web_client: httpx.AsyncClient, tmp_path: Path
) -> None:
    """Only names that exist can be deleted, so a path out of the folder reaches nothing."""
    await sign_in(web_client)
    folder = tmp_path / "skills"
    folder.mkdir()
    (folder / "weekly-email.md").write_text("# Weekly email\n\nWhen: weekly\n\n1. Write it.\n")
    (tmp_path / "user.md").write_text("private")

    listed = (await web_client.get("/api/skills")).json()
    escaped = await web_client.delete("/api/skills/..%5Cuser", headers=SAME_SITE)
    deleted = await web_client.delete("/api/skills/weekly-email", headers=SAME_SITE)

    assert listed == [
        {"id": "weekly-email", "name": "Weekly email", "when": "weekly", "steps": ["Write it."]}
    ]
    assert (escaped.status_code, deleted.status_code) == (404, 204)
    assert (tmp_path / "user.md").exists() and list(folder.iterdir()) == []


def approval_for(tool_name: str, arguments: dict[str, object], summary: str) -> Approval:
    """An approval request that is not saved anywhere."""
    return Approval(tool_name=tool_name, arguments=arguments, summary=summary)


def test_a_connector_action_is_shown_as_a_title_and_rows() -> None:
    """The owner reads "deploy → main", not GitHub's raw input; the text comes last, in full."""
    arguments = {
        "base": "main",
        "body": "Merging changes.\nTitle: not a real row",
        "head": "deploy",
        "owner": "example",
        "repo": "grove",
        "title": "Merge deploy into main",
        "project_id": "x1",
    }
    card = action_card(
        approval_for("github_create_pull_request", arguments, "Github · create pull request")
    )

    assert (card.title, card.app, card.text) == ("Open a pull request", "GitHub", None)
    assert [(field.label, field.value) for field in card.fields] == [
        ("Title", "Merge deploy into main"),
        ("Merge", "deploy → main"),
        ("Repository", "example/grove"),
        ("Description", "Merging changes.\nTitle: not a real row"),
    ]


def test_groves_own_action_shows_its_sentence_not_its_input() -> None:
    """Its sentence may leave something out on purpose, so the raw input stays on the server."""
    card = action_card(approval_for("save_note", {"text": "milk", "x": "y"}, "Save a note: milk"))

    assert (card.title, card.fields, card.text) == ("Save note", [], "Save a note: milk")
