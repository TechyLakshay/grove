"""ScheduleService: things that happen at a set time, once or repeating.

- reminder: the owner gets "⏰ Reminder: ..." (optionally about a to-do).
- action: Grove carries out an instruction and sends the result ("send me a joke at 5:19").
- brief: the morning brief.
- goal: something Grove keeps working on, with notes between runs (grove/workers/goals.py).
- trigger: "when X happens, tell me or do Y", in an app, on a web page, or sent to a webhook. It
  has no clock time, only an optional first and last day (grove/workers/triggers.py).

The worker calls claim_due() every minute. Each firing gets a row in schedule_runs, unique per
(schedule, due time), so the database itself makes sure nothing fires twice.
"""

import secrets
from datetime import datetime, time, timedelta

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import (
    MAX_DUE_LENGTH,
    HookEvent,
    RunStatus,
    Schedule,
    ScheduleKind,
    ScheduleRun,
    ScheduleStatus,
)
from grove.memory.dates import (
    DAILY,
    RepeatError,
    describe_repeat,
    first_occurrence,
    format_spoken_time,
    next_occurrence,
    parse_due,
    parse_repeat,
    repeat_interval,
    resolve_due,
    split_repeat,
)

# A firing this late is skipped instead of sent (the moment has passed).
LATE_LIMIT = timedelta(hours=6)
ACTIVE_SCHEDULE_LIMIT = 30
# How a due scheduled action is put to the agent; the web app shows such messages as a label.
SCHEDULED_ACTION_PREFIX = "[Scheduled action, set up by me earlier, due now] "
BRIEF_TITLE = "Morning brief"
WRAPUP_TITLE = "Evening wrap-up"
SCHEDULES_INTRO = (
    "Reminders and jobs that will fire at a set time (🔁 = repeating). To change one, use "
    "move_schedule or cancel_schedule with its number."
)
# Shown without their time, or the model calls them the owner's plans ("your wrap-up is at 9").
DAILY_MESSAGES = {ScheduleKind.BRIEF, ScheduleKind.WRAPUP}
DAILY_MESSAGES_LINE = (
    "Messages you send them every day, not part of their day or plans; never bring them up "
    "yourself: {messages}."
)
KIND_LABELS = {
    ScheduleKind.REMINDER: "reminder",
    ScheduleKind.ACTION: "you do",
    ScheduleKind.BRIEF: "morning brief",
    ScheduleKind.WRAPUP: "evening wrap-up",
    ScheduleKind.GOAL: "goal you work on",
    ScheduleKind.TRIGGER: "trigger, fires when it happens",
}
# Goals use the model and tools on every run, so they repeat less often than reminders may.
MIN_GOAL_INTERVAL = timedelta(hours=1)
MAX_NOTES_IN_PROMPT = 500
WINDOW_DAY_FORMAT = "%a %d %b"
# Leaves room for the days in `when_text`.
MAX_WHERE_LENGTH = 50
WEBHOOK_APP = "webhook"
HOOK_TOKEN_BYTES = 32
# A program gone wild must not fill the database.
MAX_WAITING_EVENTS = 50
MAX_EVENT_LENGTH = 4000
TRIGGER_NOT_MOVABLE = (
    "a trigger fires when something happens, not at a time. To watch on other days, cancel it "
    "and add a new one."
)
LISTED_STATUSES = (ScheduleStatus.ACTIVE, ScheduleStatus.PAUSED)


class ScheduleTimeError(ValueError):
    """The owner's words give no clear future time, or a repeat Grove cannot follow."""


class TriggerTimeError(ValueError):
    """A trigger has no clock time, so it cannot be moved to one."""


class HookNotFoundError(Exception):
    """No webhook trigger has this address (any more)."""


class HookFullError(Exception):
    """Too many events are already waiting for this webhook trigger."""


class ClaimedRun(BaseModel):
    """A schedule that is due now, claimed by this worker to run once."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    run_id: int
    schedule: Schedule


def first_run(when_text: str, repeat: str | None, now: datetime) -> tuple[datetime, str | None]:
    """When a new schedule first fires, and its repeat rule.

    The repeat may come in its own field ("daily") or inside the time ("every day at 8am").
    """
    try:
        rule = parse_repeat(repeat) if repeat else None
        found_rule, time_words = split_repeat(when_text)
    except RepeatError as error:
        raise ScheduleTimeError(str(error)) from error
    # The time words win: "every Friday 9am" with repeat "weekly" must not lose the Friday.
    rule = found_rule or rule
    if rule is None:
        moment = resolve_due(when_text, now)
        if moment is None:
            raise ScheduleTimeError(f"could not work out a future time from {when_text!r}.")
        return moment, None
    due = parse_due(time_words, now) if time_words else None
    if due is not None:
        return first_occurrence(rule, due.moment, now), rule
    # "every 2 hours" with no start time: count from now.
    interval = repeat_interval(rule)
    if interval is not None:
        return now.replace(second=0, microsecond=0) + interval, rule
    raise ScheduleTimeError(f"{when_text!r} repeats, but at what time of day?")


def trigger_window(
    starts: str | None, until: str | None, now: datetime
) -> tuple[datetime, datetime | None]:
    """From when to when a trigger watches: whole days, unless the owner said a time."""
    starts_at = now.replace(second=0, microsecond=0)
    if starts:
        first = parse_due(starts, now)
        if first is None:
            raise ScheduleTimeError(f"could not work out a first day from {starts!r}.")
        first_moment = first.moment if first.has_time else start_of_day(first.moment)
        starts_at = max(starts_at, first_moment)
    if not until:
        return starts_at, None
    last = parse_due(until, now)
    if last is None:
        raise ScheduleTimeError(f"could not work out a last day from {until!r}.")
    # "until Friday" includes Friday.
    ends_at = last.moment if last.has_time else end_of_day(last.moment)
    if ends_at <= starts_at:
        raise ScheduleTimeError("the last day is before the first one, or already over.")
    return starts_at, ends_at


def start_of_day(moment: datetime) -> datetime:
    """Midnight at the start of a moment's day."""
    return datetime.combine(moment.date(), time.min, tzinfo=moment.tzinfo)


def end_of_day(moment: datetime) -> datetime:
    """The last moment of a moment's day."""
    return datetime.combine(moment.date(), time.max, tzinfo=moment.tzinfo)


def describe_window(starts_at: datetime, ends_at: datetime | None, now: datetime) -> str:
    """A trigger's days in words: "from now on", "on Fri 01 Jan", "until Fri 01 Jan"."""
    starts_later = starts_at.date() > now.date()
    if ends_at is None:
        return f"from {starts_at:{WINDOW_DAY_FORMAT}}" if starts_later else "from now on"
    if not starts_later:
        return f"until {ends_at:{WINDOW_DAY_FORMAT}}"
    if starts_at.date() == ends_at.date():
        return f"on {starts_at:{WINDOW_DAY_FORMAT}}"
    return f"{starts_at:{WINDOW_DAY_FORMAT}} to {ends_at:{WINDOW_DAY_FORMAT}}"


def format_trigger(trigger: Schedule) -> str:
    """Write one trigger as "#s5 🔔 gmail, until Fri 01 Jan: an urgent email arrives"."""
    when = "⏸ paused" if trigger.status == ScheduleStatus.PAUSED else f"🔔 {trigger.when_text}"
    then_do = f" → {trigger.then_do}" if trigger.then_do else ""
    alone = " (approved, runs without asking)" if trigger.approved_action else ""
    return f"#s{trigger.id} {when}: {trigger.instruction}{then_do}{alone}"


def format_schedule(schedule: Schedule, clock: Clock) -> str:
    """Write one schedule as "#s4 Fri 13 Nov, 08:00 AM 🔁 every day: Morning brief"."""
    if schedule.kind == ScheduleKind.TRIGGER:
        return format_trigger(schedule)
    when = format_spoken_time(clock.local(schedule.next_run_at))
    if schedule.repeat:
        when = f"{when} 🔁 {describe_repeat(schedule.repeat)}"
    if schedule.status == ScheduleStatus.PAUSED:
        when = "⏸ paused"
    what = schedule.instruction or schedule.title
    return f"#s{schedule.id} {when}: {what}"


def format_schedules_section(schedules: list[Schedule], clock: Clock) -> str | None:
    """The active and paused schedules as a prompt section, or None if there are none."""
    if not schedules:
        return None
    others = [schedule for schedule in schedules if schedule.kind not in DAILY_MESSAGES]
    daily = [
        f"{KIND_LABELS[schedule.kind]} (#s{schedule.id})"
        for schedule in schedules
        if schedule.kind in DAILY_MESSAGES
    ]
    lines = [SCHEDULES_INTRO]
    if others:
        lines += ["", "Scheduled:", *schedule_lines(others, clock)]
    if daily:
        lines += ["", DAILY_MESSAGES_LINE.format(messages=", ".join(daily))]
    return "\n".join(lines)


def schedule_lines(schedules: list[Schedule], clock: Clock) -> list[str]:
    """One line per schedule, with what a goal has found so far under it."""
    lines = []
    for schedule in schedules:
        label = KIND_LABELS[schedule.kind]
        lines.append(f"- {format_schedule(schedule, clock)} [{label}]")
        if schedule.notes:
            lines.append(f"  Found so far (data): {schedule.notes[:MAX_NOTES_IN_PROMPT]}")
    return lines


def same_text(first: str, second: str) -> bool:
    """Whether two texts are the same apart from capitals and the end punctuation."""
    return first.casefold().rstrip(" .!") == second.casefold().rstrip(" .!")


class ScheduleService:
    """Adds, lists, changes, and fires the owner's schedules."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        """Use the given factory for database sessions and the clock for times."""
        self._session_factory = session_factory
        self.clock = clock

    async def add(
        self,
        user_id: int,
        kind: ScheduleKind,
        title: str,
        when_text: str,
        repeat: str | None = None,
        instruction: str | None = None,
        todo_id: int | None = None,
        conversation_id: int | None = None,
        ends_at: datetime | None = None,
    ) -> Schedule:
        """Save a new schedule; raises ScheduleTimeError if the time is unclear or past.

        `conversation_id` is the chat it was set up in; its results are delivered there.
        """
        next_run_at, rule = first_run(when_text, repeat, self.clock.now())
        async with self._session_factory() as session:
            # The model sometimes repeats a call; the owner must not be told the same thing twice.
            at_that_time = await session.scalars(
                select(Schedule).where(
                    Schedule.user_id == user_id,
                    Schedule.kind == kind,
                    Schedule.status == ScheduleStatus.ACTIVE,
                    Schedule.next_run_at == next_run_at,
                )
            )
            for existing in at_that_time:
                is_same_task = same_text(
                    existing.instruction or existing.title, instruction or title
                )
                if is_same_task and existing.repeat == rule and existing.todo_id == todo_id:
                    return existing
            schedule = Schedule(
                user_id=user_id,
                kind=kind,
                title=title,
                instruction=instruction,
                todo_id=todo_id,
                conversation_id=conversation_id,
                when_text=when_text,
                repeat=rule,
                next_run_at=next_run_at,
                ends_at=ends_at,
            )
            session.add(schedule)
            await session.commit()
            return schedule

    async def add_goal(
        self,
        user_id: int,
        title: str,
        instruction: str,
        when_text: str,
        repeat: str | None = None,
        until: str | None = None,
        conversation_id: int | None = None,
    ) -> Schedule:
        """Save a goal: like a repeating action, with an optional last day."""
        now = self.clock.now()
        next_run_at, rule = first_run(when_text, repeat, now)
        if rule is None:
            raise ScheduleTimeError("a goal needs a repeat, like 'every day at 9am'.")
        interval = repeat_interval(rule)
        if interval is not None and interval < MIN_GOAL_INTERVAL:
            raise ScheduleTimeError("a goal can be worked on at most once an hour.")
        ends_at = None
        if until:
            last_day = resolve_due(until, now)
            if last_day is None:
                raise ScheduleTimeError(f"could not work out an end date from {until!r}.")
            # "until Friday" includes Friday.
            ends_at = end_of_day(last_day)
            if next_run_at > ends_at:
                raise ScheduleTimeError("the end date is before the first run.")
        return await self.add(
            user_id,
            ScheduleKind.GOAL,
            title,
            when_text,
            repeat,
            instruction,
            conversation_id=conversation_id,
            ends_at=ends_at,
        )

    async def add_trigger(
        self,
        user_id: int,
        app: str,
        title: str,
        what: str,
        target: str | None = None,
        starts: str | None = None,
        until: str | None = None,
        conversation_id: int | None = None,
        where: str | None = None,
        arguments: dict[str, object] | None = None,
        then_do: str | None = None,
        seen: dict[str, str] | None = None,
    ) -> Schedule:
        """Save a trigger: watch an app from now (or a first day) until an optional last day.

        `where` names what is watched for the owner; `seen` is what is there already.
        """
        now = self.clock.now()
        starts_at, ends_at = trigger_window(starts, until, now)
        where = (where or (f"{app} {target}" if target else app))[:MAX_WHERE_LENGTH]
        is_waiting = starts_at > now
        async with self._session_factory() as session:
            trigger = Schedule(
                user_id=user_id,
                kind=ScheduleKind.TRIGGER,
                title=title,
                instruction=what,
                app=app,
                target=target,
                arguments=arguments,
                then_do=then_do,
                # What is there today says nothing about a trigger that starts next week.
                seen=None if is_waiting else seen,
                hook_token=secrets.token_urlsafe(HOOK_TOKEN_BYTES) if app == WEBHOOK_APP else None,
                conversation_id=conversation_id,
                when_text=f"{where}, {describe_window(starts_at, ends_at, now)}"[:MAX_DUE_LENGTH],
                next_run_at=starts_at,
                ends_at=ends_at,
            )
            session.add(trigger)
            await session.commit()
            return trigger

    async def approve_action(
        self, user_id: int, trigger_id: int, tool: str, arguments: dict[str, object]
    ) -> Schedule | None:
        """Let a trigger do one exact action by itself; None if there is no such trigger."""
        async with self._session_factory() as session:
            trigger = await session.scalar(
                select(Schedule).where(
                    Schedule.id == trigger_id,
                    Schedule.user_id == user_id,
                    Schedule.kind == ScheduleKind.TRIGGER,
                    Schedule.status.in_([ScheduleStatus.ACTIVE, ScheduleStatus.PAUSED]),
                )
            )
            if trigger is None:
                return None
            trigger.approved_action = {"tool": tool, "arguments": arguments}
            # A trigger that only told the owner now also acts.
            trigger.then_do = trigger.then_do or tool.replace("_", " ")
            await session.commit()
            return trigger

    async def live_triggers(self) -> list[Schedule]:
        """The triggers that should be watching now, or have ended and still need their goodbye."""
        statement = (
            select(Schedule)
            .where(
                Schedule.kind == ScheduleKind.TRIGGER,
                Schedule.status == ScheduleStatus.ACTIVE,
                Schedule.next_run_at <= self.clock.now(),
            )
            .order_by(Schedule.id)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def save_look(
        self, trigger_id: int, seen: dict[str, str], checked_at: datetime, starts_at: datetime
    ) -> None:
        """Remember what a trigger saw, unless the owner paused or changed it meanwhile."""
        statement = (
            update(Schedule)
            .where(
                Schedule.id == trigger_id,
                Schedule.status == ScheduleStatus.ACTIVE,
                # Resuming moves the start, so a look that began before a pause is dropped.
                Schedule.next_run_at == starts_at,
            )
            .values(seen=seen, checked_at=checked_at)
        )
        async with self._session_factory() as session:
            await session.execute(statement)
            await session.commit()

    async def save_progress(self, schedule_id: int, notes: str, reached: bool) -> None:
        """Keep what a goal run found; a goal that was reached stops."""
        values: dict[str, object] = {"notes": notes}
        if reached:
            values["status"] = ScheduleStatus.FINISHED
        statement = (
            update(Schedule)
            # A goal the owner cancelled during the run stays cancelled.
            .where(Schedule.id == schedule_id, Schedule.status != ScheduleStatus.CANCELLED)
            .values(**values)
        )
        async with self._session_factory() as session:
            await session.execute(statement)
            await session.commit()

    async def set_paused(self, user_id: int, schedule_id: int, paused: bool) -> Schedule | None:
        """Pause or resume a repeating schedule; None if there is nothing to change."""
        expected = ScheduleStatus.ACTIVE if paused else ScheduleStatus.PAUSED
        async with self._session_factory() as session:
            schedule = await session.get(Schedule, schedule_id)
            if (
                schedule is None
                or schedule.user_id != user_id
                or (schedule.repeat is None and schedule.kind != ScheduleKind.TRIGGER)
                or schedule.status != expected
            ):
                return None
            schedule.status = ScheduleStatus.PAUSED if paused else ScheduleStatus.ACTIVE
            now = self.clock.now()
            if schedule.kind == ScheduleKind.TRIGGER:
                if not paused:
                    # Starts afresh: what happened while paused is not told.
                    schedule.next_run_at = max(schedule.next_run_at, now)
                    schedule.checked_at = schedule.seen = None
                await session.commit()
                return schedule
            # Runs missed while paused are not made up for.
            if not paused and schedule.next_run_at <= now:
                self._move_to_next_time(schedule, now)
            await session.commit()
            return schedule

    async def active(
        self, user_id: int, limit: int = ACTIVE_SCHEDULE_LIMIT, include_paused: bool = False
    ) -> list[Schedule]:
        """The schedules that will still fire, soonest first (and the paused ones, if asked)."""
        statuses = LISTED_STATUSES if include_paused else (ScheduleStatus.ACTIVE,)
        statement = (
            select(Schedule)
            .where(Schedule.user_id == user_id, Schedule.status.in_(statuses))
            .order_by(Schedule.next_run_at, Schedule.id)
            .limit(limit)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def last_runs(self, schedule_ids: list[int]) -> dict[int, ScheduleRun]:
        """The most recent run of each of these schedules (missing if it never ran)."""
        if not schedule_ids:
            return {}
        latest_ids = (
            select(func.max(ScheduleRun.id))
            .where(ScheduleRun.schedule_id.in_(schedule_ids))
            .group_by(ScheduleRun.schedule_id)
        )
        statement = select(ScheduleRun).where(ScheduleRun.id.in_(latest_ids))
        async with self._session_factory() as session:
            runs = (await session.scalars(statement)).all()
        return {run.schedule_id: run for run in runs}

    async def cancel(self, user_id: int, schedule_id: int) -> Schedule | None:
        """Stop a schedule; None if the owner has no active schedule with that number."""
        statement = (
            update(Schedule)
            .where(
                Schedule.id == schedule_id,
                Schedule.user_id == user_id,
                Schedule.status.in_(LISTED_STATUSES),
            )
            .values(status=ScheduleStatus.CANCELLED)
            .returning(Schedule)
        )
        async with self._session_factory() as session:
            schedule = (await session.scalars(statement)).one_or_none()
            await session.commit()
        return schedule

    async def move(self, user_id: int, schedule_id: int, when_text: str) -> Schedule | None:
        """Give an active schedule a new time, keeping its repeat unless a new one is said."""
        async with self._session_factory() as session:
            schedule = await session.get(Schedule, schedule_id)
            if (
                schedule is None
                or schedule.user_id != user_id
                or schedule.status != ScheduleStatus.ACTIVE
            ):
                return None
            if schedule.kind == ScheduleKind.TRIGGER:
                raise TriggerTimeError(TRIGGER_NOT_MOVABLE)
            next_run_at, rule = first_run(when_text, schedule.repeat, self.clock.now())
            schedule.when_text = when_text
            schedule.repeat = rule
            schedule.next_run_at = next_run_at
            await session.commit()
            return schedule

    async def ensure_brief(self, user_id: int, hour: int) -> None:
        """Create the daily morning brief once; a cancelled one is never brought back."""
        await self.ensure_daily(user_id, ScheduleKind.BRIEF, BRIEF_TITLE, hour)

    async def ensure_wrapup(self, user_id: int, hour: int) -> None:
        """Create the daily evening wrap-up once; a cancelled one is never brought back."""
        await self.ensure_daily(user_id, ScheduleKind.WRAPUP, WRAPUP_TITLE, hour)

    async def ensure_daily(self, user_id: int, kind: ScheduleKind, title: str, hour: int) -> None:
        """Create a daily schedule of this kind once; after that the owner manages it."""
        exists = select(Schedule.id).where(Schedule.user_id == user_id, Schedule.kind == kind)
        async with self._session_factory() as session:
            if (await session.scalars(exists)).first() is not None:
                return
        now = self.clock.now()
        candidate = datetime.combine(now.date(), time(hour), tzinfo=now.tzinfo)
        async with self._session_factory() as session:
            session.add(
                Schedule(
                    user_id=user_id,
                    kind=kind,
                    title=title,
                    when_text=f"every day at {hour}:00",
                    repeat=DAILY,
                    next_run_at=first_occurrence(DAILY, candidate, now),
                )
            )
            await session.commit()

    async def claim_due(self) -> list[ClaimedRun]:
        """Claim every schedule due now, move it to its next time, and return the ones to run.

        Rows are locked while claiming, and each run row is unique per occurrence, so two
        workers (or a retry after a crash) never run the same occurrence twice.
        """
        now = self.clock.now()
        due = (
            select(Schedule)
            .where(
                Schedule.status == ScheduleStatus.ACTIVE,
                Schedule.next_run_at <= now,
                # Triggers have no due time; the worker watches them separately.
                Schedule.kind != ScheduleKind.TRIGGER,
            )
            .with_for_update(skip_locked=True)
        )
        claimed: list[ClaimedRun] = []
        async with self._session_factory() as session:
            for schedule in (await session.scalars(due)).all():
                run_id = await self._claim_one(session, schedule, now)
                if run_id is not None:
                    claimed.append(ClaimedRun(run_id=run_id, schedule=schedule))
            await session.commit()
        return claimed

    async def _claim_one(
        self, session: AsyncSession, schedule: Schedule, now: datetime
    ) -> int | None:
        """Log one occurrence and move the schedule on; return the run ID if it should run."""
        too_late = schedule.next_run_at < now - LATE_LIMIT
        status = RunStatus.SKIPPED if too_late else RunStatus.RUNNING
        add_run = (
            insert(ScheduleRun)
            .values(schedule_id=schedule.id, due_at=schedule.next_run_at, status=status)
            .on_conflict_do_nothing()
            .returning(ScheduleRun.id)
        )
        run_id = (await session.scalars(add_run)).one_or_none()
        self._move_to_next_time(schedule, now)
        if too_late:
            return None
        return run_id

    def _move_to_next_time(self, schedule: Schedule, now: datetime) -> None:
        """A repeating schedule gets its next time; a one-time or ended one is finished."""
        if schedule.repeat is None:
            schedule.status = ScheduleStatus.FINISHED
            return
        last = self.clock.local(schedule.next_run_at)
        schedule.next_run_at = next_occurrence(schedule.repeat, last, now)
        if schedule.ends_at is not None and schedule.next_run_at > schedule.ends_at:
            schedule.status = ScheduleStatus.FINISHED

    async def finish_run(self, run_id: int, status: RunStatus, error: str | None = None) -> None:
        """Record how a run ended."""
        statement = (
            update(ScheduleRun)
            .where(ScheduleRun.id == run_id)
            .values(status=status, error=error, finished_at=func.now())
        )
        async with self._session_factory() as session:
            await session.execute(statement)
            await session.commit()

    async def log_firing(self, trigger_id: int) -> None:
        """Record that a trigger fired, like a run of any other schedule."""
        now = self.clock.now()
        run = ScheduleRun(
            schedule_id=trigger_id, due_at=now, status=RunStatus.SENT, finished_at=now
        )
        async with self._session_factory() as session:
            session.add(run)
            await session.commit()

    async def firings_since(self, trigger_id: int, since: datetime) -> int:
        """How often a trigger fired since a moment."""
        statement = select(func.count(ScheduleRun.id)).where(
            ScheduleRun.schedule_id == trigger_id, ScheduleRun.due_at >= since
        )
        async with self._session_factory() as session:
            return await session.scalar(statement) or 0

    async def hook_token(self, user_id: int, schedule_id: int) -> str | None:
        """The secret part of a webhook trigger's address, for the owner's eyes only."""
        statement = select(Schedule.hook_token).where(
            Schedule.id == schedule_id,
            Schedule.user_id == user_id,
            Schedule.status.in_(LISTED_STATUSES),
        )
        async with self._session_factory() as session:
            return await session.scalar(statement)

    async def receive_event(self, hook_token: str, body: str) -> None:
        """Save what a program sent to a webhook address, for the worker to handle."""
        find = select(Schedule).where(
            Schedule.hook_token == hook_token, Schedule.status.in_(LISTED_STATUSES)
        )
        async with self._session_factory() as session:
            trigger = await session.scalar(find)
            if trigger is None:
                raise HookNotFoundError
            now = self.clock.now()
            has_ended = trigger.ends_at is not None and trigger.ends_at < now
            # Accepted but dropped, so the sender doesn't give up on the address.
            is_paused = trigger.status == ScheduleStatus.PAUSED
            if is_paused or has_ended or trigger.next_run_at > now:
                return
            waiting = select(func.count(HookEvent.id)).where(HookEvent.schedule_id == trigger.id)
            if (await session.scalar(waiting) or 0) >= MAX_WAITING_EVENTS:
                raise HookFullError
            # Postgres can't store NUL characters in text.
            text = body.replace("\x00", "")[:MAX_EVENT_LENGTH]
            session.add(HookEvent(schedule_id=trigger.id, body=text))
            await session.commit()

    async def waiting_events(self, trigger_id: int) -> list[HookEvent]:
        """The events of a webhook trigger that were not handled yet, oldest first."""
        statement = (
            select(HookEvent).where(HookEvent.schedule_id == trigger_id).order_by(HookEvent.id)
        )
        async with self._session_factory() as session:
            return list((await session.scalars(statement)).all())

    async def delete_events(self, event_ids: list[int]) -> None:
        """Forget events that were handled."""
        async with self._session_factory() as session:
            await session.execute(delete(HookEvent).where(HookEvent.id.in_(event_ids)))
            await session.commit()

    async def finish_trigger(self, trigger_id: int) -> int:
        """End a trigger whose last day is over, and say how often it fired."""
        fired = select(func.count(ScheduleRun.id)).where(ScheduleRun.schedule_id == trigger_id)
        finish = (
            update(Schedule)
            .where(Schedule.id == trigger_id, Schedule.status == ScheduleStatus.ACTIVE)
            .values(status=ScheduleStatus.FINISHED)
        )
        async with self._session_factory() as session:
            count = await session.scalar(fired)
            await session.execute(finish)
            await session.commit()
        return count or 0
