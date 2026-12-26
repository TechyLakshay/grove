"""Tests for schedules: once or repeating, fired exactly once per occurrence."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import RunStatus, ScheduleKind, ScheduleRun, ScheduleStatus
from grove.memory.conversations import ConversationStore
from grove.memory.schedules import (
    ScheduleService,
    ScheduleTimeError,
    first_run,
    format_schedule,
    format_schedules_section,
)
from tests.fakes import TEST_CLOCK, TEST_NOW, TEST_TIMEZONE


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time in November 2026 in the test timezone (12 Nov 2026 is a Thursday)."""
    return datetime(2026, 11, day, hour, minute, tzinfo=TEST_TIMEZONE)


def service_at(
    database_session_factory: async_sessionmaker[AsyncSession], moment: datetime
) -> ScheduleService:
    """A ScheduleService whose clock says it is `moment` (tests cannot wait for time)."""
    return ScheduleService(database_session_factory, Clock(TEST_TIMEZONE, fixed_now=moment))


@pytest.fixture
def schedules(database_session_factory: async_sessionmaker[AsyncSession]) -> ScheduleService:
    """A ScheduleService with the clock at Thursday 12 Nov, 9pm."""
    return ScheduleService(database_session_factory, TEST_CLOCK)


@pytest.fixture
async def owner_id(database_session_factory: async_sessionmaker[AsyncSession]) -> int:
    """The ID of the owner user in the test database."""
    owner = await ConversationStore(database_session_factory).get_or_create_owner()
    return owner.id


async def test_every_day_at_8_is_a_repeating_schedule(
    schedules: ScheduleService, owner_id: int
) -> None:
    """The 13 Nov request that failed: "every day at 8:00 AM" now works, first run tomorrow."""
    schedule = await schedules.add(
        owner_id, ScheduleKind.ACTION, "Greet and list tasks", "every day at 8:00 AM"
    )

    assert (schedule.repeat, schedule.next_run_at) == ("daily", local_time(13, 8))
    assert format_schedule(schedule, TEST_CLOCK) == (
        f"#s{schedule.id} Fri 13 Nov, 08:00 AM 🔁 every day: Greet and list tasks"
    )


@pytest.mark.parametrize("when", ["someday", "today 6 pm", "every day"])
async def test_unclear_or_past_times_are_refused(
    schedules: ScheduleService, owner_id: int, when: str
) -> None:
    """Vague, already past, or repeating without a time of day: nothing is saved."""
    with pytest.raises(ScheduleTimeError):
        await schedules.add(owner_id, ScheduleKind.REMINDER, "Gym", when)

    assert await schedules.active(owner_id) == []


async def test_one_time_schedule_fires_once_and_finishes(
    schedules: ScheduleService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Claimed once at its time, then finished; claiming again finds nothing."""
    await schedules.add(owner_id, ScheduleKind.REMINDER, "Call mom", "in 10 minutes")
    later = service_at(database_session_factory, TEST_NOW + timedelta(minutes=10))

    first = await later.claim_due()
    second = await later.claim_due()

    assert [run.schedule.title for run in first] == ["Call mom"]
    assert second == []
    assert await later.active(owner_id) == []


async def test_repeating_schedule_moves_to_its_next_time(
    schedules: ScheduleService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A daily 8am schedule fires Friday 8am and then waits for Saturday 8am."""
    await schedules.add(owner_id, ScheduleKind.REMINDER, "Drink water", "8am", repeat="daily")
    friday_8 = service_at(database_session_factory, local_time(13, 8))

    [run] = await friday_8.claim_due()
    [schedule] = await friday_8.active(owner_id)

    assert run.schedule.title == "Drink water"
    assert schedule.next_run_at == local_time(14, 8)


async def test_a_very_late_firing_is_skipped_and_logged(
    schedules: ScheduleService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """With the worker off for a day, the missed 8am is logged as skipped, not sent."""
    await schedules.add(owner_id, ScheduleKind.REMINDER, "Drink water", "8am", repeat="daily")
    friday_evening = service_at(database_session_factory, local_time(13, 20))

    claimed = await friday_evening.claim_due()

    assert claimed == []
    async with database_session_factory() as session:
        [run] = (await session.scalars(select(ScheduleRun))).all()
    assert run.status == RunStatus.SKIPPED
    [schedule] = await friday_evening.active(owner_id)
    assert schedule.next_run_at == local_time(14, 8)


async def test_finished_runs_are_recorded(
    schedules: ScheduleService,
    owner_id: int,
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A run starts as running and ends as sent (or failed, with the error)."""
    await schedules.add(owner_id, ScheduleKind.REMINDER, "Call mom", "in 10 minutes")
    later = service_at(database_session_factory, TEST_NOW + timedelta(minutes=10))
    [run] = await later.claim_due()

    await later.finish_run(run.run_id, RunStatus.SENT)

    async with database_session_factory() as session:
        saved = await session.get(ScheduleRun, run.run_id)
    assert (saved.status, saved.error) == (RunStatus.SENT, None)


async def test_move_keeps_the_repeat(schedules: ScheduleService, owner_id: int) -> None:
    """Moving the brief to 7am keeps it daily."""
    await schedules.ensure_brief(owner_id, hour=8)
    [brief] = await schedules.active(owner_id)

    moved = await schedules.move(owner_id, brief.id, "7am")

    assert (moved.repeat, moved.next_run_at) == ("daily", local_time(13, 7))


async def test_cancelled_schedules_stop(schedules: ScheduleService, owner_id: int) -> None:
    """A cancelled schedule is no longer active; cancelling twice finds nothing."""
    schedule = await schedules.add(owner_id, ScheduleKind.REMINDER, "Gym", "kal 7am")

    assert (await schedules.cancel(owner_id, schedule.id)).status == ScheduleStatus.CANCELLED
    assert await schedules.active(owner_id) == []
    assert await schedules.cancel(owner_id, schedule.id) is None


async def test_morning_brief_is_created_once_and_never_revived(
    schedules: ScheduleService, owner_id: int
) -> None:
    """The brief is added on first start; once the owner stops it, it stays stopped."""
    await schedules.ensure_brief(owner_id, hour=8)
    await schedules.ensure_brief(owner_id, hour=8)
    [brief] = await schedules.active(owner_id)
    assert (brief.kind, brief.repeat, brief.next_run_at) == (
        ScheduleKind.BRIEF,
        "daily",
        local_time(13, 8),
    )

    await schedules.cancel(owner_id, brief.id)
    await schedules.ensure_brief(owner_id, hour=8)

    assert await schedules.active(owner_id) == []


async def test_daily_messages_are_shown_apart_and_without_a_time(
    schedules: ScheduleService, owner_id: int
) -> None:
    """With a time, the model took them for the owner's plans; the number can still move them."""
    await schedules.ensure_wrapup(owner_id, hour=21)
    [wrapup] = await schedules.active(owner_id)
    alone = format_schedules_section([wrapup], TEST_CLOCK)
    reminder = await schedules.add(owner_id, ScheduleKind.REMINDER, "Gym", "kal 7am")
    both = format_schedules_section([wrapup, reminder], TEST_CLOCK)

    assert f"never bring them up yourself: evening wrap-up (#s{wrapup.id})." in alone
    assert "09:00 PM" not in both and "Scheduled:" not in alone
    assert f"Scheduled:\n- #s{reminder.id} " in both


async def test_evening_wrapup_is_a_daily_schedule_created_once(
    schedules: ScheduleService, owner_id: int
) -> None:
    """The wrap-up sits next to the brief, daily at its hour, and is only added once."""
    await schedules.ensure_brief(owner_id, hour=8)
    await schedules.ensure_wrapup(owner_id, hour=21)
    await schedules.ensure_wrapup(owner_id, hour=21)

    kinds = {schedule.kind: schedule for schedule in await schedules.active(owner_id)}

    assert set(kinds) == {ScheduleKind.BRIEF, ScheduleKind.WRAPUP}
    wrapup = kinds[ScheduleKind.WRAPUP]
    assert (wrapup.title, wrapup.repeat) == ("Evening wrap-up", "daily")
    assert schedules.clock.local(wrapup.next_run_at).hour == 21


async def test_a_paused_schedule_does_not_fire_and_skips_what_it_missed(
    database_session_factory: async_sessionmaker[AsyncSession],
    schedules: ScheduleService,
    owner_id: int,
) -> None:
    """Paused for two days: nothing fires, and resuming continues with the next time."""
    goal = await schedules.add_goal(owner_id, "Price", "Check it", "every day at 9am")
    await schedules.set_paused(owner_id, goal.id, paused=True)
    sunday = service_at(database_session_factory, local_time(15, 10))

    assert await sunday.claim_due() == []
    assert await sunday.active(owner_id) == []
    assert len(await sunday.active(owner_id, include_paused=True)) == 1
    resumed = await sunday.set_paused(owner_id, goal.id, paused=False)

    assert resumed is not None
    assert sunday.clock.local(resumed.next_run_at) == local_time(16, 9)


async def test_a_paused_goal_can_be_cancelled(schedules: ScheduleService, owner_id: int) -> None:
    """Cancelling works on a paused goal too, and a late run can't bring it back."""
    goal = await schedules.add_goal(owner_id, "Price", "Check it", "every day at 9am")
    await schedules.set_paused(owner_id, goal.id, paused=True)

    cancelled = await schedules.cancel(owner_id, goal.id)
    await schedules.save_progress(goal.id, "found it", reached=True)

    assert cancelled is not None
    assert await schedules.active(owner_id, include_paused=True) == []


async def test_a_goal_stops_after_its_last_day(
    database_session_factory: async_sessionmaker[AsyncSession],
    schedules: ScheduleService,
    owner_id: int,
) -> None:
    """A goal until Saturday includes Saturday's run, and there is none on Sunday."""
    await schedules.add_goal(owner_id, "Price", "Check it", "every day at 9am", until="saturday")

    statuses = []
    for day in (13, 14, 15):
        claimed = await service_at(database_session_factory, local_time(day, 9)).claim_due()
        statuses.append([run.schedule.status for run in claimed])

    assert statuses == [[ScheduleStatus.ACTIVE], [ScheduleStatus.FINISHED], []]


@pytest.mark.parametrize("repeat", [None, "weekly", "fri"])
def test_a_weekday_in_the_time_is_never_lost(repeat: str | None) -> None:
    """The model often also passes "weekly"; that once turned "every Friday" into the next day."""
    first, rule = first_run("every Friday 9:00 AM", repeat, TEST_NOW)

    assert (f"{first:%a %d %b %H:%M}", rule) == ("Fri 13 Nov 09:00", "weekly:fri")


async def test_the_same_schedule_is_only_saved_once(
    schedules: ScheduleService, owner_id: int
) -> None:
    """A repeated call returns the first one; another task at that time is still added."""

    async def ask(instruction: str) -> int:
        """Schedule a job for tomorrow 6 PM and return its ID."""
        schedule = await schedules.add(
            owner_id, ScheduleKind.ACTION, "Ask", "tomorrow 6pm", instruction=instruction
        )
        return schedule.id

    first = await ask("Ask how the interview went")

    assert await ask("ask how the interview went.") == first
    assert await ask("Tell the weather") != first
