"""The owner's Google Calendar: read events, and add, move or cancel them.

Used by the Google MCP server (google_server.py). Changes only ever touch the owner's main
calendar, and Grove asks the owner to approve each one before the server is even called
(the change tools are not in `read_only_tools` in config/connectors.yaml).
"""

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from googleapiclient.discovery import Resource
from googleapiclient.errors import HttpError
from mcp.server.mcpserver.exceptions import ToolError

MAX_DAYS = 31
MAX_EVENTS = 50
# Holidays and shared calendars are useful; dozens of them only fill the prompt.
MAX_CALENDARS = 10
MAX_DETAILS_LENGTH = 200
MAX_TITLE_LENGTH = 200
DEFAULT_DURATION_MINUTES = 60
MAX_DURATION_MINUTES = 24 * 60
DAY_FORMAT = "%a %d %b %Y"
TIME_FORMAT = "%H:%M"
PRIMARY_CALENDAR = "primary"
NO_EVENTS = "No events from {start} to {end}."
EVENT_NOT_FOUND = "There is no event {event_id} on the main calendar (it may have been deleted)."
TITLE_MISMATCH = (
    "Event {event_id} is called {actual!r}, not {expected!r}, so nothing was changed. Read "
    "the calendar again and use the event_id next to the right event."
)
NEEDS_CHANGE_LOGIN = (
    "Grove may only read the calendar so far. To let it add and change events, the owner "
    "logs in again once with: uv run grove-google-login"
)


class GoogleConnectorError(ToolError):
    """Google could not be used; the message reaches Grove (other errors are hidden)."""


def explain_http_error(error: HttpError) -> GoogleConnectorError:
    """Turn a Google API error into a message the model can pass on to the owner."""
    if error.status_code == 403 and "insufficient" in str(error.reason).lower():
        return GoogleConnectorError(NEEDS_CHANGE_LOGIN)
    if error.status_code in (404, 410):
        return GoogleConnectorError("That event was not found; it may have been deleted.")
    return GoogleConnectorError(f"Google Calendar said no: {error.reason}")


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
    """One line per event: time, title, place, calendar if not main, event_id if main."""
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
    elif event.get("id"):
        # Only main-calendar events can be changed, so only they need an ID.
        parts.append(f"(event_id: {event['id']})")
    line = " ".join(parts)
    details = " ".join(str(event.get("description", "")).split())
    if details:
        line += f"\n  {details[:MAX_DETAILS_LENGTH]}"
    return line


def group_by_day(events: list[tuple[datetime, str]], timezone: ZoneInfo) -> str:
    """Write events under a heading per day ("Sat 14 Dec 2026"), a blank line between days."""
    days: dict[date, list[str]] = {}
    for starts_at, line in events:
        days.setdefault(starts_at.astimezone(timezone).date(), []).append(line)
    blocks = [f"{day:{DAY_FORMAT}}\n" + "\n".join(lines) for day, lines in days.items()]
    return "\n\n".join(blocks)


def event_times(
    day: date, start_time: time | None, duration_minutes: int, timezone: ZoneInfo
) -> tuple[dict[str, str], dict[str, str]]:
    """The API's start and end for an event: a timed one, or all day when no time is given."""
    if start_time is None:
        return {"date": day.isoformat()}, {"date": (day + timedelta(days=1)).isoformat()}
    starts_at = datetime.combine(day, start_time, tzinfo=timezone)
    ends_at = starts_at + timedelta(minutes=duration_minutes)
    return (
        {"dateTime": starts_at.isoformat(), "timeZone": timezone.key},
        {"dateTime": ends_at.isoformat(), "timeZone": timezone.key},
    )


def describe_when(day: date, start_time: time | None, duration_minutes: int) -> str:
    """Say when an event is, for the result Grove shows: "Sun 14 Dec 2026, 07:00–08:00"."""
    if start_time is None:
        return f"{day:{DAY_FORMAT}}, all day"
    starts_at = datetime.combine(day, start_time)
    ends_at = starts_at + timedelta(minutes=duration_minutes)
    return f"{day:{DAY_FORMAT}}, {starts_at:{TIME_FORMAT}}–{ends_at:{TIME_FORMAT}}"


def same_title(first: str, second: str) -> bool:
    """Whether two event titles match, ignoring case and extra spaces."""
    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()


def duration_of(event: dict[str, Any]) -> int:
    """An event's length in minutes; all-day events count as the default length."""
    start, end = event.get("start", {}), event.get("end", {})
    if "dateTime" not in start or "dateTime" not in end:
        return DEFAULT_DURATION_MINUTES
    length = datetime.fromisoformat(end["dateTime"]) - datetime.fromisoformat(start["dateTime"])
    return int(length.total_seconds() // 60)


class Calendar:
    """The owner's calendars through the Google Calendar API (`service` from googleapiclient)."""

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

    def add_event(
        self,
        title: str,
        day: date,
        start_time: time | None,
        duration_minutes: int,
        location: str | None,
    ) -> str:
        """Add an event to the main calendar and say what was added."""
        start, end = event_times(day, start_time, duration_minutes, self.timezone())
        body: dict[str, Any] = {"summary": title, "start": start, "end": end}
        if location:
            body["location"] = location
        created = self._service.events().insert(calendarId=PRIMARY_CALENDAR, body=body).execute()
        when = describe_when(day, start_time, duration_minutes)
        return f"Added to the calendar: {title}, {when} (event_id: {created.get('id')})."

    def move_event(
        self,
        event_id: str,
        title: str,
        day: date,
        start_time: time | None,
        duration_minutes: int | None,
    ) -> str:
        """Move a main-calendar event to a new day or time, keeping its length if not given."""
        event = self._checked_event(event_id, title)
        length = duration_minutes or duration_of(event)
        start, end = event_times(day, start_time, length, self.timezone())
        self._service.events().patch(
            calendarId=PRIMARY_CALENDAR, eventId=event_id, body={"start": start, "end": end}
        ).execute()
        return f"Moved {event.get('summary')} to {describe_when(day, start_time, length)}."

    def cancel_event(self, event_id: str, title: str) -> str:
        """Delete a main-calendar event, after checking it is the one the owner approved."""
        event = self._checked_event(event_id, title)
        self._service.events().delete(calendarId=PRIMARY_CALENDAR, eventId=event_id).execute()
        return f"Cancelled {event.get('summary')}."

    def _checked_event(self, event_id: str, title: str) -> dict[str, Any]:
        """The event, but only if its title matches: a wrong ID must never change another one."""
        event = self._service.events().get(calendarId=PRIMARY_CALENDAR, eventId=event_id).execute()
        if event.get("status") == "cancelled":
            raise GoogleConnectorError(EVENT_NOT_FOUND.format(event_id=event_id))
        actual = event.get("summary") or ""
        if not same_title(actual, title):
            raise GoogleConnectorError(
                TITLE_MISMATCH.format(event_id=event_id, actual=actual, expected=title)
            )
        return event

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
