"""ScheduleService: things that happen at a set time, once or repeating.

- reminder: the owner gets "⏰ Reminder: ..." (optionally about a to-do).
- action: Grove carries out an instruction and sends the result ("send me a joke at 5:19").
- brief: the morning brief.
- goal: something Grove keeps working on, with notes between runs (grove/workers/goals.py).

The worker calls claim_due() every minute. Each firing gets a row in schedule_runs, unique per
(schedule, due time), so the database itself makes sure nothing fires twice.
"""

from datetime import datetime, time, timedelta

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import (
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
SCHEDULES_INTRO = (
    "Reminders and jobs that will fire at a set time (🔁 = repeating). To change one, use "
    "move_schedule or cancel_schedule with its number."
)
KIND_LABELS = {
    ScheduleKind.REMINDER: "reminder",
    ScheduleKind.ACTION: "you do",
    ScheduleKind.BRIEF: "morning brief",
    ScheduleKind.GOAL: "goal you work on",
}
# Goals use the model and tools on every run, so they repeat less often than reminders may.
MIN_GOAL_INTERVAL = timedelta(hours=1)
MAX_NOTES_IN_PROMPT = 500
LISTED_STATUSES = (ScheduleStatus.ACTIVE, ScheduleStatus.PAUSED)


class ScheduleTimeError(ValueError):
    """The owner's words give no clear future time, or a repeat Grove cannot follow."""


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
    rule = rule or found_rule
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


def format_schedule(schedule: Schedule, clock: Clock) -> str:
    """Write one schedule as "#s4 Fri 13 Nov, 08:00 AM 🔁 every day: Morning brief"."""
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
    lines = [SCHEDULES_INTRO, "", "Scheduled:"]
    for schedule in schedules:
        label = KIND_LABELS[schedule.kind]
        lines.append(f"- {format_schedule(schedule, clock)} [{label}]")
        if schedule.notes:
            lines.append(f"  Found so far (data): {schedule.notes[:MAX_NOTES_IN_PROMPT]}")
    return "\n".join(lines)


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
            ends_at = datetime.combine(last_day.date(), time.max, tzinfo=now.tzinfo)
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
                or schedule.repeat is None
                or schedule.status != expected
            ):
                return None
            schedule.status = ScheduleStatus.PAUSED if paused else ScheduleStatus.ACTIVE
            now = self.clock.now()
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
            next_run_at, rule = first_run(when_text, schedule.repeat, self.clock.now())
            schedule.when_text = when_text
            schedule.repeat = rule
            schedule.next_run_at = next_run_at
            await session.commit()
            return schedule

    async def ensure_brief(self, user_id: int, hour: int) -> None:
        """Create the daily morning brief once; a cancelled one is never brought back."""
        exists = select(Schedule.id).where(
            Schedule.user_id == user_id, Schedule.kind == ScheduleKind.BRIEF
        )
        async with self._session_factory() as session:
            if (await session.scalars(exists)).first() is not None:
                return
        now = self.clock.now()
        candidate = datetime.combine(now.date(), time(hour), tzinfo=now.tzinfo)
        async with self._session_factory() as session:
            session.add(
                Schedule(
                    user_id=user_id,
                    kind=ScheduleKind.BRIEF,
                    title=BRIEF_TITLE,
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
            .where(Schedule.status == ScheduleStatus.ACTIVE, Schedule.next_run_at <= now)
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
