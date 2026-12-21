"""The owner's Google Calendar: read events, and add, move or cancel them.

Part of the Google MCP server (google_server.py): the Calendar API code and its tools.
Changes only ever touch the owner's main calendar, and Grove asks the owner to approve each
one before the server is even called (the change tools are not in `read_only_tools` in
config/connectors.yaml).
"""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from googleapiclient.discovery import Resource
from mcp.server.mcpserver import MCPServer
from pydantic import Field, WithJsonSchema

from grove.tools.mcp.google_common import (
    CHANGES,
    DELETES,
    READ_ONLY,
    GoogleConnectorError,
    run_google_call,
    same_title,
)

MAX_DAYS = 31
MAX_EVENTS = 50
# Holidays and shared calendars are useful; dozens of them only fill the prompt.
MAX_CALENDARS = 10
# 24-hour clock time, "00:00" to "23:59".
CLOCK_TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"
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
APP_NAME = "Google Calendar"
NEEDS_CHANGE_LOGIN = (
    "Grove may only read the calendar so far. To let it add and change events, the owner "
    "logs in again once with: uv run grove-google-login"
)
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
# Sent to the model as plain "HH:MM" text, not JSON Schema's "time" format: that format means
# HH:MM:SS, and Groq rejects a tool call that sends "22:00" before Grove ever sees it.
ClockTime = Annotated[time, WithJsonSchema({"type": "string", "pattern": CLOCK_TIME_PATTERN})]
StartTime = Annotated[
    ClockTime | None, Field(description="Start time as HH:MM (24-hour); empty = all day.")
]
EventTitle = Annotated[str, Field(min_length=1, max_length=MAX_TITLE_LENGTH)]
EventId = Annotated[str, Field(min_length=1, description="The event_id from the calendar.")]
ExactTitle = Annotated[
    str, Field(min_length=1, description="The event's exact title, to check it is the right one.")
]
Minutes = Annotated[int, Field(ge=5, le=MAX_DURATION_MINUTES, description="Length in minutes.")]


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


# Gives a logged-in Calendar; True means the call will change events.
OpenCalendar = Callable[[bool], Calendar]


def run_on_calendar(action: Callable[[], str]) -> str:
    """Run one Calendar call with readable errors."""
    return run_google_call(action, APP_NAME, NEEDS_CHANGE_LOGIN)


def add_calendar_tools(server: MCPServer, open_calendar_for: OpenCalendar) -> None:
    """Calendar: read events; add, move and cancel them."""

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
