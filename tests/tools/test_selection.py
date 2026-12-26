"""Tests for picking the tools the model gets for a message, and for load_tools."""

import pytest
from pydantic import BaseModel

from grove.core.database import MessageRole, ToolAccess
from grove.models.router import ChatTurn
from grove.tools.registry import Tool
from grove.tools.selection import (
    CORE_GROUP,
    FIND_TOOLS_NAME,
    LARGE_GROUP_SIZE,
    LOAD_TOOLS_NAME,
    FindToolsInput,
    LoadToolsInput,
    ToolSelector,
    build_find_tools_tool,
    build_load_tools_tool,
)


class NoInput(BaseModel):
    """Takes nothing."""


async def nothing(_tool_input: BaseModel) -> str:
    """Does nothing."""
    return "ok"


def tool(name: str, connector: str | None = None, description: str | None = None) -> Tool:
    """A made-up tool with the given name."""
    return Tool(
        name=name,
        description=description or f"The {name} tool.",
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
    tool("add_trigger"),
    tool("add_goal"),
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
    assert groups["automation"] == ["add_goal", "add_trigger"]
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
        ("I'm so tired", []),
        ("let me know when CI fails", ["automation"]),
        ("jab bhi client ka mail aye mujhe batana", ["automation", "gmail"]),
        ("keep looking for a cheap flight", ["automation"]),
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
    assert sorted(selector.pick(said(message)).groups) == sorted(expected)


def test_a_follow_up_keeps_the_app_of_the_messages_before_it(selector: ToolSelector) -> None:
    """A follow-up like "reply that Tuesday works" still gets Gmail from the message before."""
    turns = said("any unread mail?", "reply that tuesday 3 works")

    assert "gmail" in selector.pick(turns).groups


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

    assert selector.pick([instructions, *said("hi")]).groups == []


def test_grove_own_replies_never_pick_apps(selector: ToolSelector) -> None:
    """Grove offering "want me to open it?" must not load the browser for the next message."""
    turns = [
        *said("what is my latest doc?"),
        ChatTurn(role=MessageRole.ASSISTANT, content="Your Journal doc. Want me to open it?"),
        *said("no thanks"),
    ]

    assert selector.pick(turns).groups == ["docs"]


def test_only_the_last_two_owner_messages_pick_apps(selector: ToolSelector) -> None:
    """An app from three messages ago is not loaded again (load_tools can still add it)."""
    turns = said("any unread mail?", "ok", "add a to-do: buy milk")

    assert selector.pick(turns).groups == []


# A big app like GitHub: more tools than LARGE_GROUP_SIZE, so they are found one by one.
GITHUB_TOOLS = [
    tool("github_get_file_contents", "github", "Get the contents of a file in a repository."),
    tool("github_list_commits", "github", "List commits of a branch in a repository."),
    tool("github_create_pull_request", "github", "Open a new pull request."),
    tool("github_list_issues", "github", "List issues in a repository."),
    *[tool(f"github_other_{number}", "github", "Something else.") for number in range(8)],
]


@pytest.fixture
def big_selector() -> ToolSelector:
    """Core tools plus a big GitHub app."""
    return ToolSelector([tool("add_todo"), *GITHUB_TOOLS])


def test_a_big_app_sends_only_the_tools_matching_the_message(big_selector: ToolSelector) -> None:
    """Reading the README of a repo gets the file tool first, never all GitHub tools."""
    assert len(GITHUB_TOOLS) > LARGE_GROUP_SIZE

    picked = big_selector.pick(said("read the README file in my github repo"))

    assert picked.groups == []
    assert picked.tools[0] == "github_get_file_contents"
    assert len(picked.tools) < len(GITHUB_TOOLS)


async def test_find_tools_adds_the_tools_that_fit_what_the_model_asks_for(
    big_selector: ToolSelector,
) -> None:
    """The model asks by what it needs; the best matches come back, then go with the next step."""
    find = build_find_tools_tool(big_selector)

    answer = await find.run(FindToolsInput(query="open a pull request", app="github"))
    nothing_found = await find.run(FindToolsInput(query="order a pizza"))

    assert answer.splitlines()[1].startswith("- github_create_pull_request: Open a new pull")
    assert nothing_found.startswith("No tool matches.")
    names = [item.name for item in big_selector.tools_for([], ["github_create_pull_request"])]
    assert names == ["add_todo", "github_create_pull_request"]


async def test_load_tools_never_loads_a_big_app_whole(big_selector: ToolSelector) -> None:
    """Asking for all of GitHub points the model to find_tools instead."""
    load = build_load_tools_tool(big_selector)

    answer = await load.run(LoadToolsInput(groups=["github"]))

    assert answer == "github is a big app: call find_tools with what you need."
    assert big_selector.known(["github"]) == []
    assert FIND_TOOLS_NAME in build_find_tools_tool(big_selector).name
