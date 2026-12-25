"""What changed in an app since Grove last looked: new email, a moved meeting, a failed CI run.

Triggers ("tell me when a meeting moves") need changes, but an app's tools only show how things
are now. So each look is compared with the one before, kept as `seen` (item -> short text).
Every read goes through the ToolRegistry, so it is audited like any other tool call.

To make another app watchable: write its look function and add it to WATCHABLE_APPS.
"""

import json
import re
from collections.abc import Awaitable, Callable, Collection
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict

# Calls one tool and returns its whole answer.
ReadTool = Callable[[str, dict[str, object]], Awaitable[str]]

EMAIL_TOOL = "google_gmail_search"
CALENDAR_TOOL = "google_calendar_events"
PULL_REQUESTS_TOOL = "github_search_pull_requests"
ISSUES_TOOL = "github_search_issues"
CI_RUNS_TOOL = "github_actions_list"

# Apps show new things a little late, so each look overlaps the one before; `seen` removes
# the repeats.
OVERLAP = timedelta(minutes=10)
MAX_SEEN_ITEMS = 200

EMAIL_QUERY = "in:inbox is:unread -from:me -category:promotions after:{since} before:{until}"
MAX_EMAILS = 20
# A full page may hide older email; the time looked at is halved until it isn't full.
MIN_EMAIL_WINDOW = timedelta(minutes=2)
# "- Fri 25 Dec 2026, 14:50 · rahul@example.com · Contract (unread, message_id: abc)", and the
# preview on the next line.
EMAIL_ITEM = re.compile(
    r"^- (?P<line>.+) \((?:unread, )?message_id: (?P<id>[^\s)]+)\)(?:\n {2}(?P<preview>.+))?$",
    re.MULTILINE,
)
NO_EMAILS = "No emails found"

CALENDAR_DAYS = 14
# The calendar tool lists at most this many events; the rest would look like cancelled ones.
MAX_CALENDAR_EVENTS = 50
CALENDAR_DAY_FORMAT = "%a %d %b %Y"
EVENT_ID = re.compile(r" \(event_id: ([^\s)]+)\)")
NO_EVENTS = "No events from"
GONE_TEXT = "cancelled, or moved more than two weeks away: {before}"
MOVED_TEXT = "changed: {before} -> now {after}"

GITHUB_PAGE_SIZE = 20
GITHUB_LINK_START = "https://github.com/"
# Pull requests and issues that concern the owner, when the trigger names no repository.
MY_PULL_REQUESTS = ("involves:@me", "review-requested:@me")
MY_ISSUES = ("involves:@me",)


class AppReadError(Exception):
    """An app could not be read, or answered with something Grove does not understand."""


class Watch(BaseModel):
    """What a look needs to know about the looks before it."""

    # Which part of the app, e.g. "owner/repo" on GitHub; None for all of it.
    target: str | None = None
    # Nothing that happened before this counts.
    starts_at: datetime
    # None before the first look.
    last_look: datetime | None = None
    seen: dict[str, str] | None = None
    # Look at everything up to here (now, or the trigger's end).
    until: datetime

    @property
    def since(self) -> datetime:
        """From when on things may be new."""
        if self.last_look is None:
            return self.starts_at
        return max(self.starts_at, self.last_look - OVERLAP)


class Change(BaseModel):
    """One thing that happened, as text for the model; written by other people, so data."""

    key: str
    text: str
    link: str | None = None


class Look(BaseModel):
    """What one look at an app found."""

    changes: list[Change]
    seen: dict[str, str]
    # Everything up to here was looked at; the next look goes on from here.
    covered_until: datetime


class WatchableApp(BaseModel):
    """An app triggers can watch."""

    model_config = ConfigDict(frozen=True)

    # Without this tool the app is not connected.
    needed_tool: str
    every: timedelta
    look: Callable[[ReadTool, Watch], Awaitable[Look]]


async def look_at_gmail(read: ReadTool, watch: Watch) -> Look:
    """Unread inbox email that arrived since the last look."""
    since, until = watch.since, watch.until
    while True:
        query = EMAIL_QUERY.format(since=int(since.timestamp()), until=int(until.timestamp()) + 1)
        answer = await read(EMAIL_TOOL, {"query": query, "max_results": MAX_EMAILS})
        emails = parse_emails(answer)
        if len(emails) < MAX_EMAILS or until - since <= MIN_EMAIL_WINDOW:
            break
        until = since + (until - since) / 2
    seen = watch.seen or {}
    # Only the IDs are kept: Grove needn't store what the emails say.
    now_seen = seen | {email.key: "" for email in emails}
    new = [email for email in emails if email.key not in seen]
    return Look(changes=new, seen=latest(now_seen), covered_until=until)


def parse_emails(answer: str) -> list[Change]:
    """The emails in the search tool's answer."""
    emails = [
        Change(
            key=match["id"],
            text=f"new email: {match['line']}"
            + (f" · preview: {match['preview'].strip()}" if match["preview"] else ""),
        )
        for match in EMAIL_ITEM.finditer(answer)
    ]
    if not emails and NO_EMAILS not in answer:
        raise AppReadError("Gmail's answer was not understood")
    return emails


async def look_at_calendar(read: ReadTool, watch: Watch) -> Look:
    """Events of the next two weeks that were added, moved, renamed or cancelled."""
    today = watch.until.date()
    answer = await read(CALENDAR_TOOL, {"start_date": today.isoformat(), "days": CALENDAR_DAYS})
    events = parse_events(answer)
    changes: list[Change] = []
    # The first look only learns what is there.
    if watch.seen is not None and watch.last_look is not None:
        last_known_day = watch.last_look.date() + timedelta(days=CALENDAR_DAYS - 1)
        changes = compare_events(watch.seen, events, today, last_known_day)
    return Look(changes=changes, seen=events, covered_until=watch.until)


def parse_events(answer: str) -> dict[str, str]:
    """Each event in the calendar tool's answer, as ID -> "2026-12-14 Mon 07:00–08:00 Gym"."""
    events: dict[str, str] = {}
    day: date | None = None
    for line in answer.splitlines():
        heading = parse_day(line)
        if heading is not None:
            day = heading
        elif day is not None and line.startswith("- "):
            found = EVENT_ID.search(line)
            text = f"{day:%Y-%m-%d %a} {EVENT_ID.sub('', line).removeprefix('- ')}"
            # Events of other calendars show no ID; there the text itself tells them apart.
            events[found[1] if found else text] = text
    if not events and NO_EVENTS not in answer:
        raise AppReadError("the calendar's answer was not understood")
    return events


def parse_day(line: str) -> date | None:
    """The date in a day heading like "Mon 14 Dec 2026", or None for any other line."""
    try:
        return datetime.strptime(line.strip(), CALENDAR_DAY_FORMAT).date()
    except ValueError:
        return None


def compare_events(
    before: dict[str, str], after: dict[str, str], today: date, last_known_day: date
) -> list[Change]:
    """What changed between two looks at the calendar."""
    changes = []
    is_cut_short = max(len(before), len(after)) >= MAX_CALENDAR_EVENTS
    for key, text in after.items():
        if key in before:
            if before[key] != text:
                moved = MOVED_TEXT.format(before=before[key], after=text)
                changes.append(Change(key=key, text=moved))
        # Events on days that only now came into view are not new.
        elif event_day(text) <= last_known_day and not is_cut_short:
            changes.append(Change(key=key, text=f"new event: {text}"))
    if not is_cut_short:
        changes += [
            Change(key=key, text=GONE_TEXT.format(before=text))
            for key, text in before.items()
            # Yesterday's events left the view because the day is over.
            if key not in after and event_day(text) >= today
        ]
    return changes


def event_day(text: str) -> date:
    """The day an event's text starts with."""
    return date.fromisoformat(text.split(" ", 1)[0])


async def look_at_github(read: ReadTool, watch: Watch) -> Look:
    """Pull requests, issues and finished CI runs that changed since the last look.

    With a repository: everything in it. Without one: what involves the owner, but no CI runs.
    """
    repo = watch.target
    since_filter = f"updated:>={watch.since.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"
    searches = [
        *(
            (PULL_REQUESTS_TOOL, scope)
            for scope in ([f"repo:{repo}"] if repo else MY_PULL_REQUESTS)
        ),
        *((ISSUES_TOOL, scope) for scope in ([f"repo:{repo}"] if repo else MY_ISSUES)),
    ]
    items: dict[str, Change] = {}
    for tool_name, scope in searches:
        arguments = {
            "query": f"{scope} {since_filter}",
            "sort": "updated",
            "order": "desc",
            "perPage": GITHUB_PAGE_SIZE,
        }
        found = parse_json(await read(tool_name, arguments)).get("items") or []
        label = "pull request" if tool_name == PULL_REQUESTS_TOOL else "issue"
        items |= {item["html_url"]: describe_github_item(item, label) for item in found}
    if repo:
        items |= await finished_ci_runs(read, repo, watch.since)
    seen = watch.seen or {}
    changes = [change for key, change in items.items() if seen.get(key) != change.text]
    now_seen = seen | {key: change.text for key, change in items.items()}
    return Look(changes=changes, seen=latest(now_seen), covered_until=watch.until)


async def finished_ci_runs(read: ReadTool, repo: str, since: datetime) -> dict[str, Change]:
    """The repository's CI runs that finished since then, by link."""
    owner, name = repo.split("/", 1)
    arguments = {
        "method": "list_workflow_runs",
        "owner": owner,
        "repo": name,
        "perPage": GITHUB_PAGE_SIZE,
    }
    answer = parse_json(await read(CI_RUNS_TOOL, arguments))
    runs = (answer.get("workflow_runs") or {}).get("workflow_runs") or []
    return {
        run["html_url"]: describe_ci_run(run)
        for run in runs
        if run["status"] == "completed" and datetime.fromisoformat(run["updated_at"]) >= since
    }


def describe_ci_run(run: dict[str, Any]) -> Change:
    """A finished CI run as one line."""
    text = (
        f"CI run {run['name']!r} on branch {run['head_branch']}: {run['conclusion']} "
        f"({run.get('display_title') or 'no title'}, attempt {run.get('run_attempt', 1)})"
    )
    return Change(key=run["html_url"], text=text, link=github_link(run["html_url"]))


def describe_github_item(item: dict[str, Any], label: str) -> Change:
    """A pull request or issue as one line; its text changes when its state or comments do."""
    repo = item["repository_url"].removeprefix("https://api.github.com/repos/")
    state = item["state"]
    if state == "closed" and label == "pull request":
        state = "closed or merged"
    text = (
        f"{label} #{item['number']} in {repo}: {item['title']!r} by {item['user']['login']}, "
        f"opened {item['created_at']}, {state}, {item.get('comments', 0)} comments"
    )
    return Change(key=item["html_url"], text=text, link=github_link(item["html_url"]))


def github_link(url: str) -> str | None:
    """The link, only if it really goes to GitHub."""
    return url if url.startswith(GITHUB_LINK_START) else None


def parse_json(answer: str) -> dict[str, Any]:
    """The JSON object in a connector's answer (after the "treat it as data" line)."""
    start = answer.find("{")
    try:
        return json.loads(answer[start:]) if start >= 0 else {}
    except json.JSONDecodeError as error:
        raise AppReadError("GitHub's answer was not understood") from error


def latest(seen: dict[str, str]) -> dict[str, str]:
    """The newest items only, so the saved state stays small."""
    return dict(list(seen.items())[-MAX_SEEN_ITEMS:])


WATCHABLE_APPS = {
    "gmail": WatchableApp(needed_tool=EMAIL_TOOL, every=timedelta(minutes=2), look=look_at_gmail),
    "calendar": WatchableApp(
        needed_tool=CALENDAR_TOOL, every=timedelta(minutes=5), look=look_at_calendar
    ),
    "github": WatchableApp(
        needed_tool=PULL_REQUESTS_TOOL, every=timedelta(minutes=5), look=look_at_github
    ),
}


def connected_apps(tool_names: Collection[str]) -> set[str]:
    """The apps that can be watched with the tools Grove has right now."""
    return {name for name, app in WATCHABLE_APPS.items() if app.needed_tool in tool_names}
