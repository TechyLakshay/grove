"""Grove's Google connector: one MCP server for the owner's Calendar, Docs and Gmail.

Each app's API code and tools live in its own module (google_calendar.py, google_docs.py,
google_gmail.py); this module logs in as the owner and puts their tools into one server.
Grove starts it like any connector (config/connectors.yaml). Only reading tools are listed
as read-only there, so the owner approves every change with ✅/❌ first. The owner logs in
once with `uv run grove-google-login` (docs/google-setup.md); the Google token is saved
encrypted with CONNECTOR_SECRET_KEY from .env, and only this server ever reads it.
"""

import argparse
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from mcp.server.mcpserver import MCPServer

from grove.tools.mcp.google_calendar import (
    NEEDS_CHANGE_LOGIN,
    Calendar,
    OpenCalendar,
    add_calendar_tools,
)
from grove.tools.mcp.google_common import GoogleConnectorError
from grove.tools.mcp.google_docs import NEEDS_DOCS_LOGIN, Docs, OpenDocs, add_docs_tools
from grove.tools.mcp.google_gmail import NEEDS_GMAIL_LOGIN, Gmail, OpenGmail, add_gmail_tools

READ_CALENDARS_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
# View and edit events (not calendars or sharing settings).
CHANGE_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
# Create, read, edit any of the owner's Google Docs.
DOCS_SCOPE = "https://www.googleapis.com/auth/documents"
# Drive is needed to find docs by name or text and to move a doc to the trash.
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
# Read, draft and send email, and change labels; never delete an email for good.
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
# Asked for at login. Adding one here means the owner logs in again once.
SCOPES = [READ_CALENDARS_SCOPE, CHANGE_EVENTS_SCOPE, DOCS_SCOPE, DRIVE_SCOPE, GMAIL_SCOPE]
CONNECTOR_FOLDER_NAME = "connectors"
CLIENT_SECRET_FILE = "google_client_secret.json"
TOKEN_FILE = "google_token.enc"
SECRET_KEY_VARIABLE = "CONNECTOR_SECRET_KEY"
# The owner's timezone from .env (passed in through `env_vars`), for email times.
TIMEZONE_VARIABLE = "TIMEZONE"
SETUP_GUIDE = "docs/google-setup.md"
NOT_CONNECTED = (
    "Google is not connected yet. The owner can connect it once with: "
    f"uv run grove-google-login (see {SETUP_GUIDE})."
)
LOGIN_EXPIRED = (
    "The Google login has expired or was removed. The owner can log in again with: "
    "uv run grove-google-login"
)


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


def owner_credentials(connector_folder: Path) -> Credentials:
    """The owner's Google login, read with the key from the environment."""
    secret_key = os.environ.get(SECRET_KEY_VARIABLE)
    if not secret_key:
        raise GoogleConnectorError(f"{SECRET_KEY_VARIABLE} is not set. {NOT_CONNECTED}")
    return fresh_credentials(TokenStore(connector_folder / TOKEN_FILE, secret_key))


def open_calendar(connector_folder: Path, for_changes: bool) -> Calendar:
    """A Calendar logged in as the owner; changes need the "edit events" permission."""
    credentials = owner_credentials(connector_folder)
    if for_changes and not credentials.has_scopes([CHANGE_EVENTS_SCOPE]):
        raise GoogleConnectorError(NEEDS_CHANGE_LOGIN)
    # cache_discovery=False: the API description ships with the library; no file cache needed.
    service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
    return Calendar(service)


def open_docs(connector_folder: Path) -> Docs:
    """Google Docs logged in as the owner; a login from before Docs was added must be redone."""
    credentials = owner_credentials(connector_folder)
    if not credentials.has_scopes([DOCS_SCOPE, DRIVE_SCOPE]):
        raise GoogleConnectorError(NEEDS_DOCS_LOGIN)
    docs_service = build("docs", "v1", credentials=credentials, cache_discovery=False)
    drive_service = build("drive", "v3", credentials=credentials, cache_discovery=False)
    return Docs(docs_service, drive_service)


def open_gmail(connector_folder: Path) -> Gmail:
    """Gmail logged in as the owner; a login from before Gmail was added must be redone."""
    credentials = owner_credentials(connector_folder)
    if not credentials.has_scopes([GMAIL_SCOPE]):
        raise GoogleConnectorError(NEEDS_GMAIL_LOGIN)
    service = build("gmail", "v1", credentials=credentials, cache_discovery=False)
    return Gmail(service, owner_timezone())


def owner_timezone() -> ZoneInfo:
    """The owner's timezone from the environment, or UTC if it is missing or misspelled."""
    try:
        return ZoneInfo(os.environ.get(TIMEZONE_VARIABLE) or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def create_server(
    open_calendar_for: OpenCalendar, open_docs_for: OpenDocs, open_gmail_for: OpenGmail
) -> MCPServer:
    """The MCP server with Grove's Google Calendar, Docs and Gmail tools."""
    server = MCPServer("google", instructions="The owner's Google Calendar, Docs and Gmail.")
    add_calendar_tools(server, open_calendar_for)
    add_docs_tools(server, open_docs_for)
    add_gmail_tools(server, open_gmail_for)
    return server


def main() -> None:
    """Run the server over stdin/stdout; Grove starts it (config/connectors.yaml)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, required=True, help="Where the token file is.")
    folder = parser.parse_args().folder
    server = create_server(
        lambda for_changes: open_calendar(folder, for_changes),
        lambda: open_docs(folder),
        lambda: open_gmail(folder),
    )
    server.run()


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
