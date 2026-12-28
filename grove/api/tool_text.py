"""How a tool and its input are shown to the owner in the web app, in words instead of code."""

import json
import re

from pydantic import BaseModel

from grove.core.database import Approval

# Tool name starts → the app the owner knows. Checked in order; the first match wins.
APP_NAMES = (
    ("google_gmail_", "Gmail"),
    ("google_calendar_", "Google Calendar"),
    ("google_docs_", "Google Docs"),
    ("github_", "GitHub"),
    ("slack_", "Slack"),
    ("calculator_", "Calculator"),
    ("browser_", "Browser"),
    ("web_", "Web search"),
    ("browse_", "Web search"),
)
TODO_TOOLS = {"add_todo", "complete_todo", "drop_todo", "move_todo"}
SCHEDULE_TOOLS = {
    "set_reminder",
    "schedule_action",
    "add_goal",
    "pause_schedule",
    "move_schedule",
    "cancel_schedule",
}
# What an approval card calls an action. Any other action shows its tool name in words.
ACTION_TITLES = {
    "google_gmail_send": "Send an email",
    "google_gmail_create_draft": "Save an email draft",
    "google_calendar_add_event": "Add a calendar event",
    "google_calendar_move_event": "Move a calendar event",
    "google_calendar_cancel_event": "Cancel a calendar event",
    "google_docs_create": "Create a document",
    "google_docs_add_text": "Add text to a document",
    "google_docs_replace_text": "Change text in a document",
    "google_docs_delete": "Delete a document",
    "slack_send": "Send a Slack message",
    "slack_edit": "Edit a Slack message",
    "slack_delete": "Delete a Slack message",
    "slack_react": "React to a Slack message",
    "github_create_pull_request": "Open a pull request",
    "github_update_pull_request": "Update a pull request",
    "github_merge_pull_request": "Merge a pull request",
    "github_issue_write": "Save an issue",
    "github_add_issue_comment": "Add a comment",
    "github_create_repository": "Create a repository",
    "github_create_branch": "Create a branch",
    "github_push_files": "Push files",
    "github_create_or_update_file": "Save a file",
    "github_delete_file": "Delete a file",
}
# Rows an owner looks for first, in this order; the others follow by name.
FIRST_FIELDS = ("to", "cc", "title", "subject", "merge", "repository", "day", "start_time")
# Written text, shown under the rows with its line breaks.
LONG_FIELDS = {"body", "text", "content", "description", "message", "old_text", "new_text"}
LONG_VALUE_LENGTH = 100
FIELD_LABELS = {
    "body": "Message",
    "text": "Text",
    "pullNumber": "Pull request",
    "issue_number": "Issue",
    "duration_minutes": "Minutes",
    "start_time": "Starts",
}


class ActionField(BaseModel):
    """One detail of an action, e.g. Subject: Demo."""

    label: str
    value: str
    is_long: bool


class ActionCard(BaseModel):
    """What an approval card shows. Tools without fields to list use `text` instead."""

    title: str
    app: str
    fields: list[ActionField]
    text: str | None


def app_for_tool(tool_name: str) -> str:
    """The app a tool belongs to, as the owner calls it: "Gmail", "To-dos", "Grove"."""
    for prefix, app in APP_NAMES:
        if tool_name.startswith(prefix):
            return app
    if tool_name in TODO_TOOLS:
        return "To-dos"
    if tool_name in SCHEDULE_TOOLS:
        return "Schedules"
    return "Grove"


def readable_action(tool_name: str) -> str:
    """A tool name without its app part, in words: google_gmail_send → "send"."""
    for prefix, _app in APP_NAMES:
        if tool_name.startswith(prefix):
            return tool_name.removeprefix(prefix).replace("_", " ") or tool_name
    return tool_name.replace("_", " ")


def action_card(approval: Approval) -> ActionCard:
    """An approval as a title and rows.

    Only connector tools list their input. Grove's own tools write a sentence for the owner, and
    it may leave something out on purpose, so theirs is shown as it is.
    """
    name = approval.tool_name
    connector, separator, _rest = approval.summary.partition(" · ")
    is_connector = bool(separator) and name.startswith(f"{connector.lower()}_")
    return ActionCard(
        title=ACTION_TITLES.get(name, readable_action(name).capitalize()),
        app=app_for_tool(name),
        fields=action_fields(name, approval.arguments) if is_connector else [],
        text=None if is_connector else approval.summary,
    )


def action_fields(tool_name: str, arguments: dict[str, object]) -> list[ActionField]:
    """The rows of a card: the ones that matter most first, written text last."""
    values = join_github_fields(arguments) if tool_name.startswith("github_") else arguments
    fields = [
        (key, action_field(key, value))
        for key, value in values.items()
        # IDs mean nothing to the owner; the title next to them says which item it is.
        if value not in (None, "", []) and not key.endswith("_id")
    ]
    fields.sort(key=lambda item: (item[1].is_long, field_rank(item[0]), item[0]))
    return [field for _key, field in fields]


def action_field(key: str, value: object) -> ActionField:
    """One input of a tool with a readable label and value."""
    text = field_text(value)
    is_long = key in LONG_FIELDS or len(text) > LONG_VALUE_LENGTH or "\n" in text
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).replace("_", " ")
    label = FIELD_LABELS.get(key, words.lower().capitalize())
    return ActionField(label=label, value=text, is_long=is_long)


def field_rank(key: str) -> int:
    """Where a row belongs among the short ones."""
    return FIRST_FIELDS.index(key) if key in FIRST_FIELDS else len(FIRST_FIELDS)


def field_text(value: object) -> str:
    """A tool's input value as the owner reads it."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return ", ".join(value)
    if isinstance(value, list | dict):
        return json.dumps(value, indent=2, ensure_ascii=False)
    return str(value).strip()


def join_github_fields(arguments: dict[str, object]) -> dict[str, object]:
    """GitHub's input as an owner says it: owner + repo and head + base are one row each."""
    values = dict(arguments)
    if values.get("owner") and values.get("repo"):
        values["repository"] = f"{values.pop('owner')}/{values.pop('repo')}"
    if values.get("head") and values.get("base"):
        values["merge"] = f"{values.pop('head')} → {values.pop('base')}"
    if "title" in values and "body" in values:
        values["description"] = values.pop("body")
    return values
