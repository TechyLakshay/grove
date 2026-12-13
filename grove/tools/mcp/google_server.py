"""Grove's Google connector: an MCP server for the owner's Google Calendar.

Reads events, and adds, moves or cancels them on the main calendar. Grove starts this server
like any connector (config/connectors.yaml); the change tools are not listed as read-only
there, so the owner approves each one with ✅/❌ first. The owner logs in once with
`uv run grove-google-login` (docs/google-setup.md); the Google token is saved encrypted with
CONNECTOR_SECRET_KEY from .env, and only this server ever reads it.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable
from datetime import date, time
from pathlib import Path
from typing import Annotated

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import Field

from grove.tools.mcp.google_calendar import (
    DEFAULT_DURATION_MINUTES,
    MAX_DAYS,
    MAX_DURATION_MINUTES,
    MAX_TITLE_LENGTH,
    NEEDS_CHANGE_LOGIN,
    Calendar,
    GoogleConnectorError,
    explain_http_error,
)

READ_CALENDARS_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
# View and edit events (not calendars or sharing settings).
CHANGE_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
# Asked for at login. Gmail etc. will be added here later, which means logging in again.
SCOPES = [READ_CALENDARS_SCOPE, CHANGE_EVENTS_SCOPE]
CONNECTOR_FOLDER_NAME = "connectors"
CLIENT_SECRET_FILE = "google_client_secret.json"
TOKEN_FILE = "google_token.enc"
SECRET_KEY_VARIABLE = "CONNECTOR_SECRET_KEY"
SETUP_GUIDE = "docs/google-setup.md"
NOT_CONNECTED = (
    "Google is not connected yet. The owner can connect it once with: "
    f"uv run grove-google-login (see {SETUP_GUIDE})."
)
LOGIN_EXPIRED = (
    "The Google login has expired or was removed. The owner can log in again with: "
    "uv run grove-google-login"
)
READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=False)
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True)
CALENDAR_EVENTS_DESCRIPTION = (
    "Read the owner's Google Calendar: events on a day or over a few days, from every "
    "calendar they show. Use it for 'what's on today/tomorrow', 'am I free at 5 on Friday', or "
    "to find an event by name with `search`. Times are in the owner's calendar timezone. "
    "Main-calendar events show an event_id, needed to move or cancel them; never show event "
    "IDs to the owner."
)
ADD_EVENT_DESCRIPTION = (
    "Add an event to the owner's main Google Calendar, when they ask to put something on their "
    "calendar or block time ('add gym with Rahul tomorrow 7am', 'block 2 to 4 for the demo'). "
    "For a nudge at a time ('remind me at 5'), use set_reminder instead. Times are in the "
    "owner's calendar timezone; leave start_time empty for an all-day event. The owner "
    "approves before it is added."
)
MOVE_EVENT_DESCRIPTION = (
    "Move an event on the owner's main calendar to a new day or time. First read the calendar "
    "with google_calendar_events to get the event's event_id and exact title. Its length stays "
    "the same unless duration_minutes is given. The owner approves before it changes."
)
CANCEL_EVENT_DESCRIPTION = (
    "Delete an event from the owner's main calendar. First read the calendar with "
    "google_calendar_events to get the event's event_id and exact title. The owner approves "
    "before it is deleted."
)

StartDate = Annotated[date, Field(description="First day, as YYYY-MM-DD.")]
EventDay = Annotated[date, Field(description="The day, as YYYY-MM-DD.")]
StartTime = Annotated[
    time | None, Field(description="Start time as HH:MM (24-hour); empty = all day.")
]
EventTitle = Annotated[str, Field(min_length=1, max_length=MAX_TITLE_LENGTH)]
EventId = Annotated[str, Field(min_length=1, description="The event_id from the calendar.")]
ExactTitle = Annotated[
    str, Field(min_length=1, description="The event's exact title, to check it is the right one.")
]
Minutes = Annotated[int, Field(ge=5, le=MAX_DURATION_MINUTES, description="Length in minutes.")]

# Gives a logged-in Calendar; True means the call will change events.
OpenCalendar = Callable[[bool], Calendar]


class TokenStore:
    """The owner's Google token, kept encrypted on disk."""

    def __init__(self, path: Path, secret_key: str) -> None:
        """Use the token file at `path`, encrypted with the key from .env."""
        self._path = path
        self._fernet = Fernet(secret_key.encode())

    def load(self) -> Credentials | None:
        """The saved login with the permissions it was given, or None before the first login."""
        if not self._path.exists():
            return None
        try:
            token_json = self._fernet.decrypt(self._path.read_bytes()).decode()
        except InvalidToken as error:
            raise GoogleConnectorError(
                f"The Google token can't be read with this {SECRET_KEY_VARIABLE}. "
                "Log in again with: uv run grove-google-login"
            ) from error
        # No scopes passed: keep the ones the owner granted, so a read-only login stays one.
        return Credentials.from_authorized_user_info(json.loads(token_json))

    def save(self, credentials: Credentials) -> None:
        """Encrypt and save the login; written to a temporary file first, then renamed."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_bytes(self._fernet.encrypt(credentials.to_json().encode()))
        temporary.replace(self._path)


def fresh_credentials(store: TokenStore) -> Credentials:
    """The saved login, renewed with Google first if it has expired."""
    credentials = store.load()
    if credentials is None:
        raise GoogleConnectorError(NOT_CONNECTED)
    if credentials.valid:
        return credentials
    if not credentials.refresh_token:
        raise GoogleConnectorError(LOGIN_EXPIRED)
    try:
        credentials.refresh(Request())
    except RefreshError as error:
        raise GoogleConnectorError(LOGIN_EXPIRED) from error
    except GoogleAuthError as error:
        raise GoogleConnectorError(f"Google could not be reached: {error}") from error
    store.save(credentials)
    return credentials


def open_calendar(connector_folder: Path, for_changes: bool) -> Calendar:
    """A Calendar logged in as the owner; changes need the "edit events" permission."""
    secret_key = os.environ.get(SECRET_KEY_VARIABLE)
    if not secret_key:
        raise GoogleConnectorError(f"{SECRET_KEY_VARIABLE} is not set. {NOT_CONNECTED}")
    credentials = fresh_credentials(TokenStore(connector_folder / TOKEN_FILE, secret_key))
    if for_changes and not credentials.has_scopes([CHANGE_EVENTS_SCOPE]):
        raise GoogleConnectorError(NEEDS_CHANGE_LOGIN)
    # cache_discovery=False: the API description ships with the library; no file cache needed.
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    return Calendar(service)


def run_on_calendar(action: Callable[[], str]) -> str:
    """Run one Calendar call, turning Google and network errors into readable messages."""
    try:
        return action()
    except HttpError as error:
        raise explain_http_error(error) from error
    except OSError as error:
        raise GoogleConnectorError(f"Google could not be reached: {error}") from error


def create_server(open_calendar_for: OpenCalendar) -> MCPServer:
    """The MCP server with Grove's Google Calendar tools."""
    server = MCPServer("google", instructions="The owner's Google Calendar.")

    @server.tool(description=CALENDAR_EVENTS_DESCRIPTION, annotations=READ_ONLY)
    def calendar_events(
        start_date: StartDate,
        days: Annotated[int, Field(ge=1, le=MAX_DAYS, description="How many days.")] = 1,
        search: Annotated[
            str | None, Field(description="Only events matching these words.")
        ] = None,
    ) -> str:
        """List calendar events."""
        return run_on_calendar(lambda: open_calendar_for(False).events(start_date, days, search))

    @server.tool(description=ADD_EVENT_DESCRIPTION, annotations=CHANGES)
    def calendar_add_event(
        title: EventTitle,
        day: EventDay,
        start_time: StartTime = None,
        duration_minutes: Minutes = DEFAULT_DURATION_MINUTES,
        location: Annotated[str | None, Field(description="Where, if said.")] = None,
    ) -> str:
        """Add a calendar event."""
        return run_on_calendar(
            lambda: open_calendar_for(True).add_event(
                title, day, start_time, duration_minutes, location
            )
        )

    @server.tool(description=MOVE_EVENT_DESCRIPTION, annotations=CHANGES)
    def calendar_move_event(
        event_id: EventId,
        title: ExactTitle,
        day: EventDay,
        start_time: StartTime = None,
        duration_minutes: Minutes | None = None,
    ) -> str:
        """Move a calendar event."""
        return run_on_calendar(
            lambda: open_calendar_for(True).move_event(
                event_id, title, day, start_time, duration_minutes
            )
        )

    @server.tool(description=CANCEL_EVENT_DESCRIPTION, annotations=DELETES)
    def calendar_cancel_event(event_id: EventId, title: ExactTitle) -> str:
        """Cancel a calendar event."""
        return run_on_calendar(lambda: open_calendar_for(True).cancel_event(event_id, title))

    return server


def main() -> None:
    """Run the server over stdin/stdout; Grove starts it (config/connectors.yaml)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True, help="Where the token file is.")
    folder = parser.parse_args().folder
    create_server(lambda for_changes: open_calendar(folder, for_changes)).run()


def login() -> None:
    """Connect Google once: `uv run grove-google-login` opens Google's sign-in page."""
    # Imported here so the server process never loads Grove's settings (and .env secrets).
    from grove.core.config import load_environment, load_settings

    folder = load_settings().grove_data_path / CONNECTOR_FOLDER_NAME
    client_secret = folder / CLIENT_SECRET_FILE
    if not client_secret.exists():
        sys.exit(f"First download your OAuth client file to {client_secret} (see {SETUP_GUIDE}).")
    secret_key = load_environment().get(SECRET_KEY_VARIABLE)
    if not secret_key:
        sys.exit(
            f"Add this line to your .env file, then run this command again:\n\n"
            f"{SECRET_KEY_VARIABLE}={Fernet.generate_key().decode()}\n"
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), SCOPES)
    # prompt="consent" makes Google ask again, so new permissions are really granted.
    credentials = flow.run_local_server(port=0, open_browser=True, prompt="consent")
    TokenStore(folder / TOKEN_FILE, secret_key).save(credentials)
    print(
        "Google is connected. If google is not enabled yet, set `enabled: true` for it in "
        "config/connectors.yaml. Then restart `uv run grove` and `uv run grove-worker`."
    )


if __name__ == "__main__":
    main()
