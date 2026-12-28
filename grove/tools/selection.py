"""Which tools the model gets for a message, so Grove stays fast with hundreds of tools.

Every tool description is sent to the model on every call, and Groq's free tier allows about
8,000 tokens a minute; with all tools that one call already used the minute up. So tools are
put in groups: the core group (to-dos, reminders, notes, the time, web search) always goes,
and another group (Gmail, Calendar, triggers and goals, ...) only when the conversation is
about it. If a guess misses, the model calls `load_tools` to add a group itself, so no tool is
ever out of reach.

Big apps (GitHub, Notion: dozens of tools) are never sent whole. Only the few tools that match
the owner's words go, and the model calls `find_tools` to fetch others by what they do.
"""

import re
from collections.abc import Sequence

from pydantic import BaseModel, Field

from grove.core.database import MessageRole, ToolAccess
from grove.models.router import ChatTurn
from grove.tools.registry import Tool

CORE_GROUP = "core"
LOAD_TOOLS_NAME = "load_tools"
FIND_TOOLS_NAME = "find_tools"
# An app with more tools than this is "big": its tools are found one by one, never sent whole.
LARGE_GROUP_SIZE = 10
# How many matching tools of a big app go with a message, and how many find_tools returns.
STARTER_TOOL_COUNT = 5
FOUND_TOOL_COUNT = 6
# Matching a word in a tool's name counts more than in its description.
NAME_MATCH_WEIGHT = 3
MIN_SEARCH_WORD_LENGTH = 3
SEARCH_STOPWORDS = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "into", "about", "what", "please"}
)
SEARCH_WORD = re.compile(r"[a-z0-9]+")
# Verbs almost every tool name has: they say little about which tool fits, so they count less.
COMMON_VERBS = frozenset(
    {
        "get",
        "list",
        "read",
        "add",
        "create",
        "update",
        "delete",
        "search",
        "write",
        "set",
        "make",
        "show",
        "open",
        "find",
        "new",
    }
)
# Short words people use for what tool names spell out.
SEARCH_SYNONYMS = {
    "pr": ("pull", "request"),
    "prs": ("pull", "request"),
    "repo": ("repository",),
    "readme": ("file", "content"),
    "doc": ("document", "file"),
    "msg": ("message",),
}
# Read tools are the usual first step (look before changing), so they are offered first.
READ_TOOL_BONUS = 1
FOUND_DESCRIPTION_LENGTH = 120
# How many of the owner's latest messages are read to pick groups: a follow-up like "reply
# to that" still gets the Gmail tools the message before it needed.
RECENT_OWNER_MESSAGES = 2
NUMBER_MATH = re.compile(r"\d\s*[-+*/x×÷%^]\s*\d")


# How to write a doc the owner would be proud of. Sent only when the docs tools are, so other
# messages don't pay for it.
DOC_WRITE_TOOL = "google_docs_create"
DOC_GUIDE = """## Writing a doc

If they give you the words ("add 'gym done' to my journal"), write just those. When you write the
content yourself (a plan, guide, summary, report):

1. Ask first only if it is personal and a main fact is missing: for a diet their weight, goal, or
   veg / non-veg; for a study plan the exam date or hours a day. Use what you already know, ask
   for the missing ones in one short message, and don't write yet. Once you have the main facts,
   write the doc straight away: assume smaller things (height, meal times, foods to avoid), say
   what you assumed, and never ask a second time.
2. Start with the answer: one or two sentences, or the few numbers that matter most.
3. Then 3 to 6 sections, with ## headings that say what is inside.
4. Use a table when items share the same details (meals, prices, a timetable, a comparison), a
   numbered list for steps, bullets for short lists, and **bold** only for a few key words.
5. Be exact: "150 g paneer, 27 g protein", not "some paneer". Add up totals, and check them.
6. Recommend one thing. Put swaps in their own short section, not "A or B or C" on every line.
7. No filler: no --- lines, no timezone or city, no general advice like "stay consistent".

Only after it is saved, say in one or two sentences what the doc covers; don't repeat it."""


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
        name="profile",
        description="change a topic in the owner's profile (work, goals, people, routine, health)",
        prefixes=("save_about_me",),
    ),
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
        name="automation",
        description="watch for something (triggers), work on a goal, pause a schedule",
        prefixes=("add_trigger", "let_trigger_", "add_goal", "pause_schedule"),
        # Broad on purpose: a missed trigger is worse than a few tools too many.
        keywords=words(
            r"when(?:ever)?",
            "if",
            "once",
            "until",
            "any news",
            r"tell me",
            r"let me know",
            r"inform",
            r"notif\w*",
            r"alert\w*",
            r"watch\w*",
            r"track\w*",
            r"monitor\w*",
            r"trigger\w*",
            r"goals?",
            r"paus\w*",
            r"resum(?:e|ing)",
            r"keep (?:an eye|checking|looking|working)",
            r"(?:without|don'?t|dont) ask\w*",
            r"no draft",
            r"just send",
            r"on (?:my )?behalf",
            r"a?sleep",
            "jab",
            "agar",
            "bata",
            r"batana",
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


class FindToolsInput(BaseModel):
    """What the model wants to do, e.g. "read a file in a repo", and optionally which app."""

    query: str = Field(min_length=2, max_length=200)
    app: str | None = None


class ToolPick(BaseModel):
    """What a message gets: whole small apps (groups) and single tools of big apps."""

    groups: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)


def search_words(text: str) -> set[str]:
    """The words of a text worth matching: lowercased, no plural "s", short forms spelled out."""
    found: set[str] = set()
    for word in SEARCH_WORD.findall(text.lower()):
        if word in SEARCH_SYNONYMS:
            found.update(SEARCH_SYNONYMS[word])
            continue
        if len(word) < MIN_SEARCH_WORD_LENGTH or word in SEARCH_STOPWORDS:
            continue
        found.add(word.removesuffix("s") if len(word) > MIN_SEARCH_WORD_LENGTH else word)
    return found


def match_score(wanted: set[str], tool: Tool, prefer_read: bool = False) -> int:
    """How well a tool fits the wanted words: name matches count most, common verbs least."""
    name_words = search_words(tool.name.replace("_", " "))
    description_words = search_words(tool.description)
    score = 0
    for word in wanted:
        weight = 1 if word in COMMON_VERBS else NAME_MATCH_WEIGHT
        if word in name_words:
            score += weight
        elif word in description_words:
            score += 1
    if score and prefer_read and tool.access == ToolAccess.READ:
        score += READ_TOOL_BONUS
    return score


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

    def is_large(self, group_name: str) -> bool:
        """Whether an app has so many tools that they are found one by one."""
        group = self.groups.get(group_name)
        return group is not None and len(group.tool_names) > LARGE_GROUP_SIZE

    def pick(self, turns: Sequence[ChatTurn]) -> ToolPick:
        """The small apps the latest turns call for, and the best tools of big ones."""
        # Only the owner's words: Grove's instructions name every app, and its own replies
        # ("want me to open it?") would load tools nobody asked for, on every later call.
        said = [turn for turn in turns if turn.role == MessageRole.USER]
        text = " ".join(turn.content for turn in said[-RECENT_OWNER_MESSAGES:])
        apps = self._apps_named_in(text)
        small = [name for name in apps if not self.is_large(name)]
        starters = [
            name
            for app in apps
            if self.is_large(app)
            for name in self.search(text, app, STARTER_TOOL_COUNT, prefer_read=True)
        ]
        return ToolPick(groups=small, tools=starters)

    def search(
        self,
        query: str,
        app: str | None = None,
        limit: int = FOUND_TOOL_COUNT,
        prefer_read: bool = False,
    ) -> list[str]:
        """The names of the optional tools that best fit what the query asks for."""
        wanted = search_words(query)
        groups = [self.groups[app]] if app in self.groups else self.optional_groups
        scored = [
            (match_score(wanted, self._tools[name], prefer_read), name)
            for group in groups
            if group.name != CORE_GROUP
            for name in group.tool_names
        ]
        best = sorted(
            (item for item in scored if item[0] > 0), key=lambda item: (-item[0], item[1])
        )
        return [name for _score, name in best[:limit]]

    def _apps_named_in(self, text: str) -> list[str]:
        """The optional groups a text calls for, by their keywords (or their own name)."""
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
        """The names that are real small optional groups (the model may ask for made-up ones).

        Big apps are left out: their tools come one by one through find_tools.
        """
        return [
            name
            for name in names
            if name in self.groups and name != CORE_GROUP and not self.is_large(name)
        ]

    def known_tools(self, names: Sequence[str]) -> list[str]:
        """The names that are real tools."""
        return [name for name in names if name in self._tools]

    def tools_for(
        self, group_names: Sequence[str] | None, tool_names: Sequence[str] = ()
    ) -> list[Tool]:
        """Core tools, the helper tools, the named groups' tools and the named single tools.

        None for the groups means every tool (a run saved before groups existed).
        """
        if group_names is None:
            return list(self._tools.values())
        wanted = {CORE_GROUP, *group_names}
        names = [
            name
            for group in wanted
            if group in self.groups
            for name in self.groups[group].tool_names
        ]
        names += [name for name in tool_names if name in self._tools]
        names += [name for name in (LOAD_TOOLS_NAME, FIND_TOOLS_NAME) if name in self._tools]
        return [self._tools[name] for name in sorted(set(names))]

    def short_description(self, tool_name: str) -> str:
        """A tool's description cut to one short line, for the find_tools answer."""
        description = self._tools[tool_name].description.split("\n")[0]
        return description[:FOUND_DESCRIPTION_LENGTH]

    @staticmethod
    def _describe(name: str, first_tool: Tool) -> str:
        """A group's one-line description, for the `load_tools` menu."""
        for rule in GROUP_RULES:
            if rule.name == name:
                return rule.description
        if name == CORE_GROUP:
            return "always available"
        return f"the {name} app ({first_tool.description[:80]})"


def group_menu(selector: ToolSelector) -> str:
    """One line per optional app, marking big ones that need find_tools."""
    return "; ".join(
        f"{group.name}: {group.description}"
        + (" (big app: use find_tools)" if selector.is_large(group.name) else "")
        for group in selector.optional_groups
    )


def build_load_tools_tool(selector: ToolSelector) -> Tool:
    """The `load_tools` tool: lists the optional groups and adds the ones the model asks for."""
    menu = group_menu(selector)

    async def load_tools(tool_input: LoadToolsInput) -> str:
        """Say which groups are now available; the agent adds their tools to its next step."""
        found = selector.known(tool_input.groups)
        large = [name for name in tool_input.groups if selector.is_large(name)]
        unknown = [name for name in tool_input.groups if name not in found and name not in large]
        lines = [f"Loaded {name}: {', '.join(selector.groups[name].tool_names)}" for name in found]
        lines += [f"{name} is a big app: call find_tools with what you need." for name in large]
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


def build_find_tools_tool(selector: ToolSelector) -> Tool:
    """The `find_tools` tool: finds tools by what they do and adds them for the next step."""
    apps = ", ".join(group.name for group in selector.optional_groups)

    async def find_tools(tool_input: FindToolsInput) -> str:
        """List the matching tools; the agent adds them to its next step."""
        found = selector.search(tool_input.query, tool_input.app)
        if not found:
            return f"No tool matches. Try other words, or one of these apps: {apps}."
        lines = [f"- {name}: {selector.short_description(name)}" for name in found]
        return "Added these tools; call them next:\n" + "\n".join(lines)

    return Tool(
        name=FIND_TOOLS_NAME,
        description=(
            "Find tools by what you need to do, e.g. query 'read a file in a repo', app 'github'."
            " The matching tools are added for your next step. Use it for big apps, or when no "
            f"tool in your list fits. Apps: {apps}."
        ),
        input_model=FindToolsInput,
        access=ToolAccess.READ,
        run=find_tools,
    )
