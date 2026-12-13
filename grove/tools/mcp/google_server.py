"""Grove's Google connector: an MCP server that reads the owner's Google Calendar.

Step 1 of Google (plan/connectors.md): Calendar, read-only. Gmail, Drive and Sheets come next.
Grove starts this server like any connector (config/connectors.yaml). The owner logs in once
with `uv run grove-google-login` (docs/google-setup.md); the Google token is saved encrypted
with CONNECTOR_SECRET_KEY from .env, and only this server ever reads it.
"""

import argparse
import json
import os
import sys
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import Resource, build
from googleapiclient.errors import HttpError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

# Read-only for now; adding Gmail or calendar writes later means logging in again.
SCOPES = ["https://www.googleapis.com/auth/calendar.readonly"]
CONNECTOR_FOLDER_NAME = "connectors"
CLIENT_SECRET_FILE = "google_client_secret.json"
TOKEN_FILE = "google_token.enc"
SECRET_KEY_VARIABLE = "CONNECTOR_SECRET_KEY"
SETUP_GUIDE = "docs/google-setup.md"
MAX_DAYS = 31
MAX_EVENTS = 50
# Holidays and shared calendars are useful; dozens of them only fill the prompt.
MAX_CALENDARS = 10
MAX_DETAILS_LENGTH = 200
DAY_FORMAT = "%a %d %b %Y"
TIME_FORMAT = "%H:%M"
PRIMARY_CALENDAR = "primary"
CALENDAR_EVENTS_DESCRIPTION = (
    "Read the owner's Google Calendar: events on a day or over a few days, from every "
    "calendar they show. Use it for 'what's on today/tomorrow', 'am I free at 5 on Friday', or "
    "to find an event by name with `search`. Times are in the owner's calendar timezone."
)
NOT_CONNECTED = (
    "Google is not connected yet. The owner can connect it once with: "
    f"uv run grove-google-login (see {SETUP_GUIDE})."
)
LOGIN_EXPIRED = (
    "The Google login has expired or was removed. The owner can log in again with: "
    "uv run grove-google-login"
)
NO_EVENTS = "No events from {start} to {end}."


class GoogleConnectorError(ToolError):
    """Google could not be read; the message reaches Grove (other errors are hidden)."""


class TokenStore:
    """The owner's Google token, kept encrypted on disk."""

    def __init__(self, path: Path, secret_key: str) -> None:
        """Use the token file at `path`, encrypted with the key from .env."""
        self._path = path
        self._fernet = Fernet(secret_key.encode())

    def load(self) -> Credentials | None:
        """The saved login, or None if the owner has not logged in yet."""
        if not self._path.exists():
            return None
        try:
            token_json = self._fernet.decrypt(self._path.read_bytes()).decode()
        except InvalidToken as error:
            raise GoogleConnectorError(
                f"The Google token can't be read with this {SECRET_KEY_VARIABLE}. "
                "Log in again with: uv run grove-google-login"
            ) from error
        return Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)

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


def day_window(start: date, days: int, timezone: ZoneInfo) -> tuple[datetime, datetime]:
    """From midnight on `start` to midnight after the last day, in the calendar's timezone."""
    window_start = datetime.combine(start, time.min, tzinfo=timezone)
    return window_start, window_start + timedelta(days=days)


def event_start(event: dict[str, Any], timezone: ZoneInfo) -> datetime:
    """When an event starts; all-day events start at midnight."""
    start = event.get("start", {})
    if "dateTime" in start:
        return datetime.fromisoformat(start["dateTime"]).astimezone(timezone)
    return datetime.combine(date.fromisoformat(start["date"]), time.min, tzinfo=timezone)


def format_event(event: dict[str, Any], timezone: ZoneInfo, calendar_name: str | None) -> str:
    """One line per event: time, title, place, short details, and its calendar if not main."""
    if "dateTime" in event.get("start", {}):
        end = datetime.fromisoformat(event["end"]["dateTime"]).astimezone(timezone)
        when = f"{event_start(event, timezone):{TIME_FORMAT}}–{end:{TIME_FORMAT}}"
    else:
        when = "all day"
    parts = [f"- {when} {event.get('summary') or '(no title)'}"]
    if event.get("location"):
        parts.append(f"at {event['location']}")
    if calendar_name:
        parts.append(f"[{calendar_name} calendar]")
    line = " ".join(parts)
    details = " ".join(str(event.get("description", "")).split())
    if details:
        line += f"\n  {details[:MAX_DETAILS_LENGTH]}"
    return line


class CalendarReader:
    """Reads events through the Google Calendar API (`service` from googleapiclient)."""

    def __init__(self, service: Resource) -> None:
        """Use an authorised Calendar API client."""
        self._service = service

    def timezone(self) -> ZoneInfo:
        """The owner's calendar timezone, e.g. Asia/Kolkata."""
        settings = self._service.calendars().get(calendarId=PRIMARY_CALENDAR).execute()
        try:
            return ZoneInfo(settings.get("timeZone", "UTC"))
        except ZoneInfoNotFoundError:
            return ZoneInfo("UTC")

    def visible_calendars(self) -> list[tuple[str, str | None]]:
        """(calendar ID, name) for each calendar the owner shows; the main one has no name."""
        listing = self._service.calendarList().list().execute()
        calendars = []
        for item in listing.get("items", []):
            if not item.get("selected") and not item.get("primary"):
                continue
            name = None if item.get("primary") else item.get("summaryOverride", item["summary"])
            calendars.append((item["id"], name))
        return calendars[:MAX_CALENDARS]

    def events(self, start: date, days: int, search: str | None) -> str:
        """Every event in the window, from all shown calendars, grouped by day."""
        timezone = self.timezone()
        window_start, window_end = day_window(start, days, timezone)
        found: list[tuple[datetime, str]] = []
        for calendar_id, calendar_name in self.visible_calendars():
            for event in self._list(calendar_id, window_start, window_end, search):
                line = format_event(event, timezone, calendar_name)
                found.append((event_start(event, timezone), line))
        last_day = window_end - timedelta(days=1)
        if not found:
            return NO_EVENTS.format(
                start=f"{window_start:{DAY_FORMAT}}", end=f"{last_day:{DAY_FORMAT}}"
            )
        return group_by_day(sorted(found)[:MAX_EVENTS], timezone)

    def _list(
        self, calendar_id: str, window_start: datetime, window_end: datetime, search: str | None
    ) -> list[dict[str, Any]]:
        """One calendar's events in the window; repeating events come as single dates."""
        request = self._service.events().list(
            calendarId=calendar_id,
            timeMin=window_start.isoformat(),
            timeMax=window_end.isoformat(),
            singleEvents=True,
            orderBy="startTime",
            maxResults=MAX_EVENTS,
            q=search,
        )
        events = request.execute().get("items", [])
        return [event for event in events if event.get("status") != "cancelled"]


def group_by_day(events: list[tuple[datetime, str]], timezone: ZoneInfo) -> str:
    """Write events under a heading per day ("Sat 14 Dec 2026"), a blank line between days."""
    days: dict[date, list[str]] = {}
    for starts_at, line in events:
        days.setdefault(starts_at.astimezone(timezone).date(), []).append(line)
    blocks = [f"{day:{DAY_FORMAT}}\n" + "\n".join(lines) for day, lines in days.items()]
    return "\n\n".join(blocks)


def open_calendar(connector_folder: Path) -> CalendarReader:
    """A CalendarReader logged in as the owner, with the token from the connector folder."""
    secret_key = os.environ.get(SECRET_KEY_VARIABLE)
    if not secret_key:
        raise GoogleConnectorError(f"{SECRET_KEY_VARIABLE} is not set. {NOT_CONNECTED}")
    credentials = fresh_credentials(TokenStore(connector_folder / TOKEN_FILE, secret_key))
    # cache_discovery=False: the API description ships with the library; no file cache needed.
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    return CalendarReader(service)


def create_server(open_reader: Callable[[], CalendarReader]) -> MCPServer:
    """The MCP server with Grove's Google tools; `open_reader` gives a logged-in reader."""
    server = MCPServer("google", instructions="The owner's Google Calendar, read-only.")

    @server.tool(
        description=CALENDAR_EVENTS_DESCRIPTION,
        annotations=ToolAnnotations(read_only_hint=True),
    )
    def calendar_events(
        start_date: Annotated[date, Field(description="First day, as YYYY-MM-DD.")],
        days: Annotated[int, Field(ge=1, le=MAX_DAYS, description="How many days.")] = 1,
        search: Annotated[
            str | None, Field(description="Only events matching these words.")
        ] = None,
    ) -> str:
        """List calendar events."""
        try:
            return open_reader().events(start_date, days, search)
        except HttpError as error:
            raise GoogleConnectorError(f"Google Calendar said no: {error.reason}") from error
        except OSError as error:
            raise GoogleConnectorError(f"Google could not be reached: {error}") from error

    return server


def main() -> None:
    """Run the server over stdin/stdout; Grove starts it (config/connectors.yaml)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True, help="Where the token file is.")
    folder = parser.parse_args().folder
    create_server(lambda: open_calendar(folder)).run()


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
    credentials = flow.run_local_server(port=0, open_browser=True)
    TokenStore(folder / TOKEN_FILE, secret_key).save(credentials)
    print(
        "Google is connected. Now set `enabled: true` for google in config/connectors.yaml "
        "and restart `uv run grove` and `uv run grove-worker`."
    )


if __name__ == "__main__":
    main()
