"""The parts every trigger shares, and looks at things that are not one special app.

A look compares how something is now with `seen`, what the look before it found:
- web page: its lines of text. Web search: links that were not there before.
- any connected app: the answer of one of its read tools.
- files: what lies in the owner's inbox folder. Webhook: events other programs sent.
Gmail, Calendar and GitHub have their own looks in grove/tools/changes.py.
"""

import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from grove.core.database import ToolAccess, ToolCallStatus
from grove.tools.registry import ToolRegistry

# Calls one tool and returns its whole answer.
ReadTool = Callable[[str, dict[str, object]], Awaitable[str]]

PAGE_TOOL = "browse_page"
SEARCH_TOOL = "web_search"
SEARCH_RESULTS = 8
MAX_SEEN_LINKS = 200
# "1. Title", then the link and the snippet on lines of their own (see builtin/web.py).
SEARCH_ITEM = re.compile(
    r"^\d+\. (?P<title>.*)\n {3}(?P<link>https?://\S+)\n {3}(?P<snippet>.*)$", re.MULTILINE
)

# Apps show new things a little late, so each look overlaps the one before; `seen` removes
# the repeats.
OVERLAP = timedelta(minutes=10)
MAX_PIECES = 400
MAX_PIECE_LENGTH = 1000
MAX_CHANGE_LENGTH = 4000
# These change on every visit without anything having happened.
NOISE = re.compile(
    r"\b(?:just now|\d+\s*(?:s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|days?) ago"
    r"|[\d.,]+[km]? views?)\b",
    re.IGNORECASE,
)
# Connector answers start with this kind of line, then an empty one.
DATA_NOTE = re.compile(r"\AResult from the .+\n\n")
FIRST_LOOK_TEXT = "FIRST LOOK, nothing has changed yet. It says now: {text}"
EMPTY_PAGE = "the page showed no readable text"

INBOX_FOLDER = "inbox"
# A file touched this recently may still be being copied.
SETTLE_TIME = timedelta(seconds=5)
UNFINISHED_SUFFIXES = {".part", ".crdownload", ".tmp", ".download"}
TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".log", ".yaml", ".yml", ".xml", ".html"}
MAX_FILES = 500


class AppReadError(Exception):
    """An app could not be read, or answered with something Grove does not understand."""


class Change(BaseModel):
    """One thing that happened, as text for the model; written by other people, so data."""

    key: str
    text: str
    link: str | None = None


class Watch(BaseModel):
    """What a look needs to know about the looks before it."""

    # Which part of the app: "owner/repo", a page's address, search words, or a tool's name.
    target: str | None = None
    # For any connected app: what to pass to the tool named in `target`.
    arguments: dict[str, object] | None = None
    # Nothing that happened before this counts.
    starts_at: datetime
    # None before the first look.
    last_look: datetime | None = None
    seen: dict[str, str] | None = None
    # Look at everything up to here (now, or the trigger's end).
    until: datetime
    # The folder a files trigger watches.
    inbox: Path | None = None
    # What arrived for a webhook trigger since the last look.
    events: list[Change] = []

    @property
    def since(self) -> datetime:
        """From when on things may be new."""
        if self.last_look is None:
            return self.starts_at
        return max(self.starts_at, self.last_look - OVERLAP)


class Look(BaseModel):
    """What one look at an app found."""

    changes: list[Change]
    seen: dict[str, str]
    # Everything up to here was looked at; the next look goes on from here.
    covered_until: datetime


def make_reader(registry: ToolRegistry, run_id: str) -> ReadTool:
    """A function that calls read tools through the registry, so every call is audited."""

    async def read(tool_name: str, arguments: dict[str, object]) -> str:
        """Call one read tool and return its whole answer."""
        tool = registry.find(tool_name)
        # Nobody approves what a trigger does, so it may only ever look.
        if tool is None or tool.access != ToolAccess.READ:
            raise AppReadError(f"there is no read tool named {tool_name!r}")
        result = await registry.call(run_id, tool_name, arguments, full_output=True)
        if result.status != ToolCallStatus.OK:
            raise AppReadError(result.output)
        return result.output

    return read


async def look_at_page(read: ReadTool, watch: Watch) -> Look:
    """What was added to or removed from a web page's text."""
    answer = await read(PAGE_TOOL, {"url": watch.target})
    # The first line only says which page this is.
    pieces = split_pieces(answer.partition("\n")[2])
    if not pieces:
        raise AppReadError(EMPTY_PAGE)
    return compare_pieces(watch, pieces, link=watch.target)


async def look_at_tool(read: ReadTool, watch: Watch) -> Look:
    """What is different in the answer of any connected app's read tool."""
    answer = await read(watch.target or "", watch.arguments or {})
    return compare_pieces(watch, split_pieces(DATA_NOTE.sub("", answer)))


async def look_at_search(read: ReadTool, watch: Watch) -> Look:
    """Search results whose links did not come up before."""
    answer = await read(SEARCH_TOOL, {"query": watch.target, "max_results": SEARCH_RESULTS})
    seen = watch.seen or {}
    found = {item["link"]: item for item in SEARCH_ITEM.finditer(answer)}
    changes = [
        Change(key=short_key(link), text=f"{item['title']}: {item['snippet']}", link=link)
        for link, item in found.items()
        # The first look only learns what is already known.
        if watch.seen is not None and link not in seen
    ]
    # With the time it last came up, so the links dropped first are the oldest ones.
    now_seen = seen | dict.fromkeys(found, watch.until.isoformat())
    newest = sorted(now_seen.items(), key=lambda entry: entry[1])[-MAX_SEEN_LINKS:]
    return Look(changes=changes, seen=dict(newest), covered_until=watch.until)


async def look_at_files(_: ReadTool, watch: Watch) -> Look:
    """Files that were added to or changed in the inbox folder."""
    if watch.inbox is None:
        raise AppReadError("there is no inbox folder")
    files = await asyncio.to_thread(list_files, watch.inbox, watch.until)
    seen = watch.seen
    changes = []
    if seen is not None:
        new = [name for name, version in files.items() if seen.get(name) != version]
        changes = [
            await asyncio.to_thread(describe_file, watch.inbox / name, name in seen) for name in new
        ]
    return Look(changes=changes, seen=files, covered_until=watch.until)


async def look_at_webhook(_: ReadTool, watch: Watch) -> Look:
    """The events that arrived; the watcher has already fetched them."""
    return Look(changes=watch.events, seen={}, covered_until=watch.until)


def split_pieces(answer: str) -> dict[str, str]:
    """An answer as comparable parts: the items of a JSON list, or else its lines."""
    items = json_items(answer)
    if items is None:
        lines = (" ".join(line.split()) for line in answer.splitlines())
        # Lines without a letter or digit are only layout, like "|---|---|".
        texts = {short_key(NOISE.sub("", line)): line for line in lines if re.search(r"\w", line)}
    else:
        texts = {item_key(item): json.dumps(item, ensure_ascii=False) for item in items}
    return {key: text[:MAX_PIECE_LENGTH] for key, text in list(texts.items())[:MAX_PIECES]}


def json_items(answer: str) -> list[Any] | None:
    """The list inside a JSON answer (e.g. its "results"); None if it is not JSON."""
    try:
        data = json.loads(answer)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict):
        lists = [value for value in data.values() if isinstance(value, list)]
        # No list: every field is a part of its own.
        data = lists[0] if lists else [{name: value} for name, value in data.items()]
    return data if isinstance(data, list) else [data]


def item_key(item: object) -> str:
    """What stays the same when an item changes: its ID or link, else its whole text."""
    if isinstance(item, dict):
        for name in ("id", "url", "key"):
            if item.get(name):
                return short_key(str(item[name]))
    return short_key(json.dumps(item))


def compare_pieces(watch: Watch, now: dict[str, str], link: str | None = None) -> Look:
    """Everything that differs from the last look, as one change."""
    before = watch.seen
    if before is None:
        # What the owner waits for may already be true ("tell me when it's under 60k").
        text = FIRST_LOOK_TEXT.format(text=" | ".join(now.values()))
    else:
        parts = [
            f"NEW: {text}"
            for key, text in now.items()
            if key not in before or NOISE.sub("", before[key]) != NOISE.sub("", text)
        ]
        parts += [f"GONE: {text}" for key, text in before.items() if key not in now]
        text = " | ".join(parts)
    changes = []
    if text:
        text = text[:MAX_CHANGE_LENGTH]
        changes = [Change(key=short_key(f"{watch.target}{text}"), text=text, link=link)]
    return Look(changes=changes, seen=now, covered_until=watch.until)


def list_files(inbox: Path, now: datetime) -> dict[str, str]:
    """The finished files directly in the folder, as name -> size and time of change."""
    inbox.mkdir(parents=True, exist_ok=True)
    files = {}
    for path in sorted(inbox.iterdir()):
        # A link could point to any file on the machine.
        if path.is_symlink() or not path.is_file() or path.name.startswith("."):
            continue
        details = path.stat()
        is_fresh = now.timestamp() - details.st_mtime < SETTLE_TIME.total_seconds()
        if path.suffix.lower() in UNFINISHED_SUFFIXES or is_fresh:
            continue
        files[path.name] = f"{details.st_size}-{details.st_mtime_ns}"
    return dict(list(files.items())[:MAX_FILES])


def describe_file(path: Path, is_known: bool) -> Change:
    """A new or changed file as one line, with the start of its text if it is a text file."""
    label = "changed file" if is_known else "new file"
    try:
        details = path.stat()
        text = f"{label} {path.name!r}, {details.st_size:,} bytes"
        if path.suffix.lower() in TEXT_SUFFIXES:
            with path.open(encoding="utf-8", errors="replace") as file:
                text += f", says: {one_line(file.read(MAX_CHANGE_LENGTH))}"
    except OSError as error:
        raise AppReadError(f"{path.name} could not be read: {error}") from error
    return Change(key=short_key(f"{path.name}{details.st_mtime_ns}"), text=text)


def one_line(text: str) -> str:
    """Text without line breaks, so it can't look like another numbered change."""
    return " ".join(text.split())


def short_key(text: str) -> str:
    """A short fingerprint of a text."""
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def source_name(app: str, target: str | None) -> str:
    """What a trigger watches, in a few words for the owner."""
    if app == "web_page":
        return urlsplit(target or "").hostname or "a web page"
    if app == "web_search":
        return f"web news on '{target}'"
    if app == "files":
        return "inbox folder"
    if app == "other":
        return (target or "app").split("_", 1)[0]
    return f"{app} {target}" if target else app
