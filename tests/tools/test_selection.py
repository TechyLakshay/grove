"""Tests for picking the tools the model gets for a message, and for load_tools."""

import pytest
from pydantic import BaseModel

from grove.core.database import MessageRole, ToolAccess
from grove.models.router import ChatTurn
from grove.tools.registry import Tool
from grove.tools.selection import (
    CORE_GROUP,
    LOAD_TOOLS_NAME,
    LoadToolsInput,
    ToolSelector,
    build_load_tools_tool,
)


class NoInput(BaseModel):
    """Takes nothing."""


async def nothing(_tool_input: BaseModel) -> str:
    """Does nothing."""
    return "ok"


def tool(name: str, connector: str | None = None) -> Tool:
    """A made-up tool with the given name."""
    return Tool(
        name=name,
        description=f"The {name} tool.",
        input_model=NoInput,
        access=ToolAccess.READ,
        run=nothing,
        connector=connector,
    )


TOOLS = [
    tool("add_todo"),
    tool("set_reminder"),
    tool("web_search"),
    tool("move_todo"),
    tool("cancel_schedule"),
    tool("browser_open"),
    tool("google_gmail_search", "google"),
    tool("google_gmail_send", "google"),
    tool("google_calendar_events", "google"),
    tool("google_docs_read", "google"),
    tool("calculator_calculate", "calculator"),
    tool("slack_read", "slack"),
    tool("slack_send", "slack"),
    tool("github_list_issues", "github"),
]


def said(*texts: str) -> list[ChatTurn]:
    """The owner's messages as chat turns."""
    return [ChatTurn(role=MessageRole.USER, content=text) for text in texts]


@pytest.fixture
def selector() -> ToolSelector:
    """A selector over the made-up tools, with load_tools added like the app does."""
    base = ToolSelector(TOOLS)
    return ToolSelector([*TOOLS, build_load_tools_tool(base)])


def test_tools_are_grouped_by_app_and_new_connectors_get_their_own_group(
    selector: ToolSelector,
) -> None:
    """Google splits into Gmail, Calendar and Docs; an unknown app is its own group."""
    groups = {name: sorted(group.tool_names) for name, group in selector.groups.items()}

    assert groups[CORE_GROUP] == ["add_todo", "set_reminder", "web_search"]
    assert groups["gmail"] == ["google_gmail_search", "google_gmail_send"]
    assert groups["manage"] == ["cancel_schedule", "move_todo"]
    assert groups["github"] == ["github_list_issues"]
    assert groups["slack"] == ["slack_read", "slack_send"]
    assert LOAD_TOOLS_NAME not in [name for group in groups.values() for name in group]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("hi", []),
        ("add a to-do: buy milk", []),
        ("any unread mail?", ["gmail"]),
        ("how much is my power bill?", ["gmail"]),
        ("what's on my calendar tomorrow?", ["calendar"]),
        ("summarise my journal doc", ["docs"]),
        ("open amazon.in and find a kettle", ["browser"]),
        ("18% of 2450 split 4 ways", ["calculator"]),
        ("what is 120*4", ["calculator"]),
        ("cancel the 5 pm reminder", ["calendar", "manage"]),
        ("show my github issues", ["github"]),
        ("any PRs waiting on grove?", ["github"]),
        ("list the commits in my repo", ["github"]),
        ("I have an issue with my branch manager", []),
        ("anything new on slack?", ["slack"]),
        ("reply in the design channel thread", ["gmail", "slack"]),
        ("DM Rahul that I am late", ["slack"]),
    ],
)
def test_groups_are_picked_from_the_words_of_the_message(
    selector: ToolSelector, message: str, expected: list[str]
) -> None:
    """Only the apps the message talks about are added to the core tools."""
    assert sorted(selector.pick(said(message))) == sorted(expected)


def test_a_follow_up_keeps_the_app_of_the_messages_before_it(selector: ToolSelector) -> None:
    """A follow-up like "reply that Tuesday works" still gets Gmail from the message before."""
    turns = said("any unread mail?", "reply that tuesday 3 works")

    assert "gmail" in selector.pick(turns)


def test_the_model_gets_core_tools_load_tools_and_the_picked_groups(
    selector: ToolSelector,
) -> None:
    """Gmail's tools join the core ones; everything else stays out; None means all."""
    names = [item.name for item in selector.tools_for(["gmail"])]

    assert names == sorted(
        ["add_todo", "set_reminder", "web_search", LOAD_TOOLS_NAME]
        + ["google_gmail_search", "google_gmail_send"]
    )
    assert len(selector.tools_for(None)) == len(TOOLS) + 1


async def test_load_tools_lists_groups_and_says_what_it_loaded(selector: ToolSelector) -> None:
    """Known groups are loaded; made-up ones get the menu back; core can't be "loaded"."""
    load = build_load_tools_tool(selector)

    loaded = await load.run(LoadToolsInput(groups=["gmail", "fax", CORE_GROUP]))

    assert "Loaded gmail: google_gmail_search, google_gmail_send" in loaded
    assert "No such group: fax, core" in loaded
    assert "calendar: the owner's Google Calendar" in load.description
    assert selector.known(["docs", "fax", CORE_GROUP]) == ["docs"]


def test_grove_own_instructions_never_pick_apps(selector: ToolSelector) -> None:
    """The system turn mentions every app; only the owner's words count."""
    instructions = ChatTurn(
        role=MessageRole.SYSTEM, content="You can read email, the calendar, docs and websites."
    )

    assert selector.pick([instructions, *said("hi")]) == []


def test_grove_own_replies_never_pick_apps(selector: ToolSelector) -> None:
    """Grove offering "want me to open it?" must not load the browser for the next message."""
    turns = [
        *said("what is my latest doc?"),
        ChatTurn(role=MessageRole.ASSISTANT, content="Your Journal doc. Want me to open it?"),
        *said("no thanks"),
    ]

    assert selector.pick(turns) == ["docs"]


def test_only_the_last_two_owner_messages_pick_apps(selector: ToolSelector) -> None:
    """An app from three messages ago is not loaded again (load_tools can still add it)."""
    turns = said("any unread mail?", "ok", "add a to-do: buy milk")

    assert selector.pick(turns) == []
