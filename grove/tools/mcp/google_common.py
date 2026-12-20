"""What Grove's Google apps (Calendar, Docs, Gmail) share: errors, tool labels, safety checks.

Each app lives in its own module (google_calendar.py, google_docs.py, google_gmail.py) with
its API code and its MCP tools; google_server.py logs in and puts them into one server.
"""

from collections.abc import Callable

from googleapiclient.errors import HttpError
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

READ_ONLY = ToolAnnotations(read_only_hint=True)
CHANGES = ToolAnnotations(read_only_hint=False, destructive_hint=False)
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True)
# Sending reaches other people and can't be taken back.
SENDS = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)
API_TURNED_OFF = (
    "The {app} API is turned off in the owner's Google Cloud project. The owner turns it on "
    "(docs/google-setup.md, step 2), waits a minute, then tries again."
)
NOT_FOUND = "That was not found in {app}; it may have been deleted."


class GoogleConnectorError(ToolError):
    """Google could not be used; the message reaches Grove (other errors are hidden)."""


def explain_google_error(error: HttpError, app: str, needs_login: str) -> GoogleConnectorError:
    """Turn a Google API error into a message the model can pass on to the owner."""
    reason = str(error.reason).lower()
    if error.status_code == 403 and "insufficient" in reason:
        return GoogleConnectorError(needs_login)
    if error.status_code == 403 and ("has not been used" in reason or "is disabled" in reason):
        return GoogleConnectorError(API_TURNED_OFF.format(app=app))
    if error.status_code in (404, 410):
        return GoogleConnectorError(NOT_FOUND.format(app=app))
    return GoogleConnectorError(f"{app} said no: {error.reason}")


def run_google_call(action: Callable[[], str], app: str, needs_login: str) -> str:
    """Run one Google call, turning Google and network errors into readable messages."""
    try:
        return action()
    except HttpError as error:
        raise explain_google_error(error, app, needs_login) from error
    except OSError as error:
        raise GoogleConnectorError(f"Google could not be reached: {error}") from error


def same_title(first: str, second: str) -> bool:
    """Whether two titles match, ignoring case and extra spaces."""
    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()
