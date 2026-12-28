"""Tests for the skill library: a liked task becomes a recipe that is found again."""

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.database import AuditLogEntry, Channel, Message, MessageRole, ToolAccess, Vote
from grove.learning.skills import Skill, parse_skill, render_skill
from grove.memory.conversations import ConversationStore
from tests.api.test_approvals_flow import make_chat_service
from tests.fakes import TEST_NOW

RECIPE = {
    "worth_saving": True,
    "name": "Weekly shopping list",
    "when_to_use": "The owner wants their shopping for the week on the list",
    "steps": ["Add each thing as its own to-do with add_todo."],
}


def adds(*titles: str) -> AIMessage:
    """The model adds several to-dos in one step."""
    calls = [
        {"name": "add_todo", "args": {"title": title}, "id": f"call-{title}"} for title in titles
    ]
    return AIMessage(content="", tool_calls=calls)


async def test_a_liked_task_becomes_a_recipe_for_the_next_one(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """👍 on a task with three steps saves a file; a similar request gets it, others don't."""
    replies = [
        adds("milk", "eggs", "bread"),
        AIMessage(content="All three are on your list."),
        AIMessage(content=json.dumps(RECIPE)),
    ]
    chat = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    conversation_id = await chat.start_new_conversation(Channel.WEB)
    reply = await chat.reply(conversation_id, "put my shopping on the list: milk, eggs, bread")

    assert await chat.save_vote(reply.message_id, Vote.UP)
    await chat.wait_for_background_tasks()

    [skill] = await chat._skills.all()
    assert (skill.slug, skill.tools) == ("weekly-shopping-list", ["add_todo"])
    assert (tmp_path / "skills" / "weekly-shopping-list.md").exists()
    owner_id = await chat.get_owner_id()
    [notification], _ = await ConversationStore(database_session_factory).latest_notifications(
        owner_id
    )
    assert "Weekly shopping list" in notification.text
    message = Message(role=MessageRole.USER, content="hi", created_at=TEST_NOW)
    similar, tools = await chat._build_prompt(owner_id, "shopping again please", [message])
    other, _ = await chat._build_prompt(owner_id, "hello", [message])
    assert "Add each thing as its own to-do" in similar[0].content and tools == ["add_todo"]
    assert "A recipe that worked before" not in other[0].content


async def test_small_tasks_and_downvotes_teach_no_recipe(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two steps, only looking things up, or a 👎: no recipe, and the model isn't asked."""
    replies = [adds("milk", "eggs"), AIMessage(content="Done.")]
    replies += [adds("a", "b", "c"), AIMessage(content="Done again.")]
    chat = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    conversation_id = await chat.start_new_conversation(Channel.WEB)

    small = await chat.reply(conversation_id, "add milk and eggs")
    await chat.save_vote(small.message_id, Vote.UP)
    await chat.wait_for_background_tasks()
    looked_up = [AuditLogEntry(tool_name="web_search", access=ToolAccess.READ, arguments={})] * 3
    assert await chat._skills.learn("weather in three cities", looked_up) is None
    disliked = await chat.reply(conversation_id, "add a, b and c")
    await chat.save_vote(disliked.message_id, Vote.DOWN)
    await chat.wait_for_background_tasks()

    assert await chat._skills.all() == []


async def test_what_grove_sends_unasked_is_not_taken_for_an_answer(
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 👍 on a check-in must not save the owner's earlier request as a recipe."""
    replies = [adds("a", "b", "c"), AIMessage(content="Done.")]
    chat = make_chat_service(replies, database_session_factory, tmp_path, monkeypatch)
    store = ConversationStore(database_session_factory)
    conversation_id = await chat.start_new_conversation(Channel.WEB)
    reply = await chat.reply(conversation_id, "add a, b and c")
    check_in = await store.add_message(conversation_id, "assistant", "Rahul is waiting.")
    await store.add_notification(conversation_id, "Rahul is waiting.")

    assert await store.request_for(check_in.id) is None
    assert (await store.request_for(reply.message_id)).content == "add a, b and c"


def test_a_skill_file_can_be_edited_by_hand() -> None:
    """Writing and reading give the same skill; a file without steps is skipped."""
    skill = Skill(
        slug="weekly-email",
        name="Weekly email",
        when_to_use="The owner wants the week summed up",
        tools=["google_calendar_events", "google_gmail_send"],
        steps=["Read the calendar.", "Send it."],
    )

    assert parse_skill("weekly-email", render_skill(skill)) == skill
    assert parse_skill("notes", "# Just notes\n\nNothing here.") is None
