"""Tests for understanding "when": due dates, Hinglish times, and repeat rules."""

from datetime import datetime

import pytest

from grove.memory.dates import (
    RepeatError,
    describe_repeat,
    next_occurrence,
    parse_repeat,
    resolve_due,
    split_repeat,
)
from tests.fakes import TEST_NOW, TEST_TIMEZONE


def local_time(day: int, hour: int, minute: int = 0) -> datetime:
    """A time in November 2026 in the test timezone (12 Nov 2026 is a Thursday)."""
    return datetime(2026, 11, day, hour, minute, tzinfo=TEST_TIMEZONE)


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        ("Saturday", local_time(14, 9)),
        ("by 21 Nov", local_time(21, 9)),
        ("Friday 5pm", local_time(13, 17)),
        ("tomorrow morning", local_time(13, 9)),
        ("kal", local_time(13, 9)),
        ("parso", local_time(14, 9)),
        ("kal subah 7 baje", local_time(13, 7)),
        ("kal shaam 6 baje", local_time(13, 18)),
        ("raat 10 baje", local_time(12, 22)),
        ("tonight 10pm", local_time(12, 22)),
        ("today 11 pm", local_time(12, 23)),
        ("in 10 minutes", local_time(12, 21, 10)),
        ("kal 5.19 pm", local_time(13, 17, 19)),
        ("kal 9.30 baje", local_time(13, 9, 30)),
        ("kal subah 7:15", local_time(13, 7, 15)),
        ("raat 10.45 baje", local_time(12, 22, 45)),
        ("tomorrow at 7.05", local_time(13, 7, 5)),
        ("tomorrow at 7", local_time(13, 7)),
        ("today 6 pm", None),
        ("next week", None),
        ("November", None),
        ("someday", None),
        ("yesterday", None),
    ],
)
def test_due_words_become_real_dates(due: str, expected: datetime | None) -> None:
    """Said on Thursday 12 Nov at 9pm: days get 9am, times are kept, vague or past get None."""
    assert resolve_due(due, TEST_NOW) == expected


@pytest.mark.parametrize(
    ("text", "rule", "rest"),
    [
        ("every day at 8:00 AM", "daily", "at 8:00 AM"),
        ("roz subah 7 baje", "daily", "subah 7 baje"),
        ("har din raat 9 baje", "daily", "raat 9 baje"),
        ("every weekday 7am", "weekdays", "7am"),
        ("weekends 11am", "weekends", "11am"),
        ("every monday and thursday 9am", "weekly:mon,thu", "9am"),
        ("mondays 8am", "weekly:mon", "8am"),
        ("every week on sunday 10am", "weekly", "sunday 10am"),
        ("every 2 hours", "every:2h", ""),
        ("every 30 minutes", "every:30m", ""),
        ("monday 9am", None, "monday 9am"),
        ("tomorrow 6 pm", None, "tomorrow 6 pm"),
    ],
)
def test_repeat_phrases_are_found_in_the_time(text: str, rule: str | None, rest: str) -> None:
    """A repeat inside the time is found and taken out; "monday 9am" alone is once."""
    assert split_repeat(text) == (rule, rest)


@pytest.mark.parametrize(
    ("text", "rule"),
    [("daily", "daily"), ("mon, thu", "weekly:mon,thu"), ("hourly", "every:1h")],
)
def test_repeat_field_values(text: str, rule: str) -> None:
    """The repeat field takes plain words and day names."""
    assert parse_repeat(text) == rule


@pytest.mark.parametrize("text", ["sometimes", "every 5 minutes"])
def test_unusable_repeats_are_refused(text: str) -> None:
    """Vague repeats, and repeats so short they would be spam, are refused."""
    with pytest.raises(RepeatError):
        parse_repeat(text)


@pytest.mark.parametrize(
    ("rule", "after", "expected"),
    [
        ("daily", local_time(12, 8), local_time(13, 8)),
        # Friday 8am -> skips the weekend -> Monday 8am.
        ("weekdays", local_time(13, 8), local_time(16, 8)),
        ("weekly:mon,thu", local_time(16, 9), local_time(19, 9)),
        ("weekly", local_time(15, 10), local_time(22, 10)),
        ("every:2h", local_time(12, 22), local_time(13, 0)),
    ],
)
def test_next_occurrence(rule: str, after: datetime, expected: datetime) -> None:
    """Each rule moves to its next time, keeping the time of day."""
    assert next_occurrence(rule, after, after) == expected


def test_missed_occurrences_are_skipped_not_sent_in_a_burst() -> None:
    """A daily 8am schedule, with the worker off for 3 days, fires next at the coming 8am."""
    three_days_later = local_time(15, 12)

    assert next_occurrence("daily", local_time(12, 8), three_days_later) == local_time(16, 8)


@pytest.mark.parametrize(
    ("rule", "words"),
    [
        ("daily", "every day"),
        ("weekdays", "every weekday"),
        ("weekly:mon,thu", "every Mon, Thu"),
        ("every:2h", "every 2 hours"),
        ("every:1h", "every hour"),
        ("every:30m", "every 30 minutes"),
    ],
)
def test_rules_in_words(rule: str, words: str) -> None:
    """Rules are shown to the owner in plain words."""
    assert describe_repeat(rule) == words


@pytest.mark.parametrize(
    ("due", "expected_day"),
    [("tomorrow 8am", 16), ("kal subah 7 baje", 16), ("day after tomorrow", 18)],
)
def test_after_midnight_tomorrow_means_the_day_just_started(due: str, expected_day: int) -> None:
    """At 12:40 AM on 16 Nov the owner has not slept yet: "tomorrow" is the 16th."""
    just_after_midnight = datetime(2026, 11, 16, 0, 40, tzinfo=TEST_TIMEZONE)

    moment = resolve_due(due, just_after_midnight)

    assert moment is not None
    assert moment.day == expected_day
