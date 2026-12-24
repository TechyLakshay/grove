"""Which tools the model gets for a message, so Grove stays fast with hundreds of tools.

Every tool description is sent to the model on every call, and Groq's free tier allows about
8,000 tokens a minute; with all tools that one call already used the minute up. So tools are
put in groups: the core group (to-dos, reminders, notes, the time, web search) always goes,
and an app's group (Gmail, Calendar, Docs, the browser, ...) only when the conversation is
about it. If a guess misses, the model calls `load_tools` to add a group itself, so no tool is
ever out of reach.
"""

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from grove.core.database import MessageRole, ToolAccess
from grove.models.router import ChatTurn
from grove.tools.registry import Tool

CORE_GROUP = "core"
LOAD_TOOLS_NAME = "load_tools"
# How many of the owner's latest messages are read to pick groups: a follow-up like "reply
# to that" still gets the Gmail tools the message before it needed.
RECENT_OWNER_MESSAGES = 2
NUMBER_MATH = re.compile(r"\d\s*[-+*/x×÷%^]\s*\d")


class GroupRule(BaseModel):
    """How tools join a group (by name start) and which words in a message call for it."""

    name: str
    description: str
    prefixes: tuple[str, ...]
    keywords: re.Pattern[str] | None = None

    model_config = {"arbitrary_types_allowed": True}


def words(*options: str) -> re.Pattern[str]:
    """A case-insensitive pattern matching any of the words or phrases as whole words."""
    return re.compile(r"\b(?:" + "|".join(options) + r")\b", re.IGNORECASE)


# Checked in order; a tool joins the first group whose name start it has.
GROUP_RULES = (
    GroupRule(
        name="manage",
        description="change or remove existing to-dos and schedules (move, drop, cancel)",
        prefixes=("move_todo", "drop_todo", "move_schedule", "cancel_schedule"),
        keywords=words(
            r"schedul\w*",
            # Common misspellings: "shecule", "shedule", "scedule", "schedual".
            r"s?c?h?e[cd]h?u[a-z]?l\w*",
            "timing",
            r"remind\w*",
            "wrong",
            "fix",
            "didn't ask",
            "not what",
            "cancel",
            "move",
            "change",
            "reschedule",
            "postpone",
            "shift",
            "stop",
            "drop",
            "remove",
            "delete",
            "clear",
            "earlier",
            "later",
            "instead",
            "update",
            "edit",
            "rename",
            "don't remind",
            "no longer",
            "hatao",
            "badlo",
        ),
    ),
    GroupRule(
        name="gmail",
        description="the owner's email: search, read, draft and send (Gmail)",
        prefixes=("google_gmail_",),
        keywords=words(
            r"e-?mails?",
            r"mails?",
            "inbox",
            "gmail",
            "unread",
            r"repl(?:y|ies|ied)",
            r"drafts?",
            r"messages? from",
            "send it",
            "forward",
            "newsletter",
            # Things that arrive by email: "how much is my power bill?"
            r"bills?",
            r"invoices?",
            r"receipts?",
            r"statements?",
            r"subscriptions?",
        ),
    ),
    GroupRule(
        name="slack",
        description="the owner's Slack: channels, DMs, read, search, send, react",
        prefixes=("slack_",),
        keywords=words(
            "slack",
            r"channels?",
            r"dms?",
            r"direct messages?",
            "thread",
            r"workspace",
            r"ping(?:ed)?",
            r"react(?:ion)?",
            r"post(?:ed)? (?:in|on|to)",
        ),
    ),
    GroupRule(
        name="github",
        description="the owner's GitHub: repos, code, commits, issues, pull requests",
        prefixes=("github_",),
        # Not plain "issue" or "branch": everyday words that would load GitHub for nothing.
        keywords=words(
            "github",
            r"repos?",
            r"repositor(?:y|ies)",
            r"pull requests?",
            r"prs?",
            r"commits?",
            r"github issues?",
        ),
    ),
    GroupRule(
        name="calendar",
        description="the owner's Google Calendar: events, free time; add, move, cancel",
        prefixes=("google_calendar_",),
        keywords=words(
            "calendar",
            r"meetings?",
            r"events?",
            r"appointments?",
            "agenda",
            "busy",
            "free",
            r"my day",
            "today",
            "tonight",
            "tomorrow",
            r"this week",
            r"next week",
            "weekend",
            r"(?:mon|tues|wednes|thurs|fri|satur|sun)day",
            "plan",
            "schedule",
            "aaj",
            "kal",
            r"\d{1,2}\s?(?:am|pm)",
            "gym",
            "call",
        ),
    ),
    GroupRule(
        name="docs",
        description="the owner's Google Docs: find, read, create, edit, delete",
        prefixes=("google_docs_",),
        keywords=words(
            r"docs?",
            r"documents?",
            "google doc",
            "journal",
            r"notes doc",
            "resume",
            "cv",
            r"write[- ]?up",
            "article",
            "essay",
        ),
    ),
    GroupRule(
        name="browser",
        description="a real web browser: open sites, click, type, screenshots, shopping carts",
        prefixes=("browser_",),
        # Not "buy", "order" or "book": to-dos say those all the time ("buy milk").
        keywords=words(
            "website",
            "site",
            "browser",
            "browse",
            "open",
            "page",
            "click",
            "screenshot",
            "amazon",
            "flipkart",
            "myntra",
            "swiggy",
            "zomato",
            "cart",
            "checkout",
            "shopping",
            "online",
            r"sign(?:ed)? in",
            r"log ?in",
            "url",
            "link",
        ),
    ),
    GroupRule(
        name="calculator",
        description="exact maths: totals, percentages, splitting a bill",
        prefixes=("calculator_",),
        keywords=words(
            "calculate",
            "calc",
            "percent",
            "percentage",
            "split",
            "sum",
            "total",
            "tip",
            "average",
            "math",
            "maths",
            "emi",
            "interest",
        ),
    ),
)
# Hints that work for any app: "https://", "amazon.in" -> the browser.
URL_HINT = re.compile(r"https?://|\b[\w-]+\.(?:com|in|org|net|io|co)\b", re.IGNORECASE)


class ToolGroup(BaseModel):
    """A named set of tools that are sent to the model together."""

    name: str
    description: str
    tool_names: list[str] = Field(default_factory=list)


class LoadToolsInput(BaseModel):
    """The groups the model wants added for the rest of this reply."""

    groups: list[str] = Field(min_length=1, max_length=10)


def group_name_for(tool: Tool) -> str:
    """The group a tool belongs to: a known app's group, its connector's, or core."""
    for rule in GROUP_RULES:
        if tool.name.startswith(rule.prefixes):
            return rule.name
    # A connector tool is named "<connector>_<tool>"; new apps get their own group.
    if tool.connector is not None:
        return tool.connector
    return CORE_GROUP


class ToolSelector:
    """Puts tools in groups and picks the groups a conversation needs."""

    def __init__(self, tools: Sequence[Tool]) -> None:
        """Group every tool except `load_tools` itself (that one always goes with core)."""
        self._tools = {tool.name: tool for tool in tools}
        self.groups: dict[str, ToolGroup] = {}
        for tool in tools:
            if tool.name == LOAD_TOOLS_NAME:
                continue
            name = group_name_for(tool)
            group = self.groups.setdefault(
                name, ToolGroup(name=name, description=self._describe(name, tool))
            )
            group.tool_names.append(tool.name)

    @property
    def optional_groups(self) -> list[ToolGroup]:
        """Every group except core, in a stable order."""
        return [group for name, group in sorted(self.groups.items()) if name != CORE_GROUP]

    def pick(self, turns: Sequence[ChatTurn]) -> list[str]:
        """The optional groups the latest turns call for, by their words."""
        # Only the owner's words: Grove's instructions name every app, and its own replies
        # ("want me to open it?") would load tools nobody asked for, on every later call.
        said = [turn for turn in turns if turn.role == MessageRole.USER]
        text = " ".join(turn.content for turn in said[-RECENT_OWNER_MESSAGES:])
        picked = []
        for group in self.optional_groups:
            rule = next((rule for rule in GROUP_RULES if rule.name == group.name), None)
            pattern = rule.keywords if rule is not None else words(re.escape(group.name))
            if pattern is not None and pattern.search(text):
                picked.append(group.name)
        if "browser" in self.groups and "browser" not in picked and URL_HINT.search(text):
            picked.append("browser")
        if "calculator" in self.groups and "calculator" not in picked and NUMBER_MATH.search(text):
            picked.append("calculator")
        return picked

    def known(self, names: Sequence[str]) -> list[str]:
        """The names that are real optional groups (the model may ask for made-up ones)."""
        return [name for name in names if name in self.groups and name != CORE_GROUP]

    def tools_for(self, group_names: Sequence[str] | None) -> list[Tool]:
        """Core tools, `load_tools`, and the named groups' tools; None means every tool."""
        if group_names is None:
            return list(self._tools.values())
        wanted = {CORE_GROUP, *group_names}
        names = [
            name
            for group in wanted
            if group in self.groups
            for name in self.groups[group].tool_names
        ]
        if LOAD_TOOLS_NAME in self._tools:
            names.append(LOAD_TOOLS_NAME)
        return [self._tools[name] for name in sorted(set(names))]

    @staticmethod
    def _describe(name: str, first_tool: Tool) -> str:
        """A group's one-line description, for the `load_tools` menu."""
        for rule in GROUP_RULES:
            if rule.name == name:
                return rule.description
        if name == CORE_GROUP:
            return "always available"
        return f"the {name} app ({first_tool.description[:80]})"


def build_load_tools_tool(selector: ToolSelector) -> Tool:
    """The `load_tools` tool: lists the optional groups and adds the ones the model asks for."""
    menu = "; ".join(f"{group.name}: {group.description}" for group in selector.optional_groups)

    async def load_tools(tool_input: LoadToolsInput) -> str:
        """Say which groups are now available; the agent adds their tools to its next step."""
        found = selector.known(tool_input.groups)
        unknown = [name for name in tool_input.groups if name not in found]
        lines = [f"Loaded {name}: {', '.join(selector.groups[name].tool_names)}" for name in found]
        if unknown:
            lines.append(f"No such group: {', '.join(unknown)}. Groups: {menu}")
        return "\n".join(lines) or f"Nothing loaded. Groups: {menu}"

    return Tool(
        name=LOAD_TOOLS_NAME,
        description=(
            "Add more tools for the rest of this reply. Use it when the task needs an app whose "
            f"tools are not in your list yet, then call those tools. Groups: {menu}."
        ),
        input_model=LoadToolsInput,
        access=ToolAccess.READ,
        run=load_tools,
    )
