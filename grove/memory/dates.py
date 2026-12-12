"""Understanding "when": due dates, times, and repeat rules, worked out in code.

Done in code, not by the LLM: small models got "next Friday" and "every weekday" wrong.
- resolve_due("kal subah 7 baje", now) -> Friday 07:00
- split_repeat("every day at 8am") -> ("daily", "at 8am")
- next_occurrence("weekdays", last_run, now) -> the next weekday at the same time
"""

import re
from datetime import date, datetime, time, timedelta

from dateparser.date import DateDataParser
from pydantic import BaseModel

# dateparser reads English only; these common Hinglish words are swapped in first.
HINGLISH_DAY_WORDS = {"aaj": "today", "kal": "tomorrow", "parso": "day after tomorrow"}
HINGLISH_DAY_PATTERN = re.compile(rf"\b({'|'.join(HINGLISH_DAY_WORDS)})\b", re.IGNORECASE)
# "7 baje" = "7 o'clock"; "subah 7" = "7 am"; "shaam 6" / "raat 9" = "6 pm" / "9 pm".
# Minutes may be given too: "9:30 baje", "subah 7:15".
BAJE_PATTERN = re.compile(r"\b(\d{1,2}(?::\d{2})?)\s*baje\b", re.IGNORECASE)
MORNING_PATTERN = re.compile(r"\bsubah\s+(\d{1,2}(?::\d{2})?)(?![:\d])", re.IGNORECASE)
EVENING_PATTERN = re.compile(r"\b(shaam|sham|raat)\s+(\d{1,2}(?::\d{2})?)(?![:\d])", re.IGNORECASE)
# "5.19 pm", "at 9.30", "9.30 baje": a dot used instead of a colon. Only next to "at", am/pm,
# or baje, so a date like "21.11" is left alone.
DOTTED_TIME_PATTERN = re.compile(
    r"(?<=\bat )(\d{1,2})\.([0-5]\d)\b|\b(\d{1,2})\.([0-5]\d)(?=\s*(?:am|pm|baje)\b)",
    re.IGNORECASE,
)
# "at 9" alone: dateparser cannot read it, "at 9:00" it can.
BARE_HOUR_PATTERN = re.compile(r"\bat\s+(\d{1,2})\b(?![:.]|\s*(?:am|pm|baje)\b)", re.IGNORECASE)
# "9pm", "9 pm", "10:30": dateparser keeps such a time but may still call the whole thing a
# "day" (e.g. "today 9pm"), so an explicit time in the text is trusted over its label.
EXPLICIT_TIME_PATTERN = re.compile(
    r"\b\d{1,2}(:\d{2})?\s*(am|pm)\b|\b\d{1,2}:\d{2}\b", re.IGNORECASE
)
# Before 4 AM people have not slept yet, so "tomorrow" means the day that has just started.
LATE_NIGHT_END_HOUR = 4
TOMORROW_PATTERN = re.compile(r"(?<!after )\btomorrow\b", re.IGNORECASE)
# What dateparser says the text named: an exact time, a part of the day ("tonight"), or a day.
TIMED_PERIODS = {"time", "part_of_day"}
DAY_PERIOD = "day"
# A day without a time ("Saturday") is due that morning, so a reminder comes before the day.
DEFAULT_DUE_TIME = time(9, 0)
SPOKEN_TIME_FORMAT = "%a %d %b, %I:%M %p"
SPOKEN_DAY_FORMAT = "%a %d %b"

# Repeat rules, stored as short text in schedules.repeat.
DAILY = "daily"
WEEKDAYS = "weekdays"
WEEKENDS = "weekends"
WEEKLY = "weekly"
WEEKLY_ON_PREFIX = "weekly:"
EVERY_PREFIX = "every:"
DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_WORD = r"(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?"
PLURAL_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)days"
# Shorter repeats would mostly be spam (and cost a model call each time for actions).
MIN_REPEAT_INTERVAL = timedelta(minutes=15)
REPEAT_PATTERNS = [
    (re.compile(r"\bevery\s+(\d+)\s*(minutes?|mins?|hours?|hrs?)\b", re.IGNORECASE), None),
    (re.compile(r"\b(hourly|every\s+hour)\b", re.IGNORECASE), f"{EVERY_PREFIX}1h"),
    (
        re.compile(r"\b(every\s*day|everyday|daily|each\s+day|har\s+din|roz(ana)?)\b", re.I),
        DAILY,
    ),
    (
        re.compile(
            r"\b(every\s+)?weekdays\b|\bevery\s+weekday\b|\bmon(day)?\s*(-|to)\s*fri(day)?\b", re.I
        ),
        WEEKDAYS,
    ),
    (re.compile(r"\b(every\s+)?weekends\b|\bevery\s+weekend\b", re.IGNORECASE), WEEKENDS),
    (re.compile(rf"\bevery\s+({DAY_WORD}(?:\s*(?:,|and|&)\s*{DAY_WORD})*)", re.I), "days"),
    # "mondays and thursdays": a plural day name means every week, even without "every".
    (re.compile(rf"\b({PLURAL_DAY}(?:\s*(?:,|and|&)\s*{PLURAL_DAY})*)\b", re.I), "days"),
    (re.compile(r"\b(weekly|every\s+week)\b", re.IGNORECASE), WEEKLY),
]
# In the repeat field itself, plain day names also count ("mon, thu").
PLAIN_DAYS_PATTERN = re.compile(rf"\b{DAY_WORD}\b", re.IGNORECASE)
LEFTOVER_WORDS = re.compile(r"^\s*(and|on|,)\s*|\s*(,|and|on)\s*$", re.IGNORECASE)


class RepeatError(ValueError):
    """A repeat rule Grove cannot follow, e.g. "every 2 minutes" or "sometimes"."""


class Due(BaseModel):
    """A worked-out due moment, and whether a time of day was actually said."""

    moment: datetime
    has_time: bool


def colon_time(match: re.Match[str]) -> str:
    """Write a matched dotted time ("5.19") with a colon ("5:19")."""
    hour = match[1] or match[3]
    minute = match[2] or match[4]
    return f"{hour}:{minute}"


def to_plain_english(due: str, now: datetime) -> str:
    """Rewrite Hinglish and awkward phrases dateparser misreads, e.g. "kal subah 7 baje"."""
    text = DOTTED_TIME_PATTERN.sub(colon_time, due)
    text = BARE_HOUR_PATTERN.sub(r"at \1:00", text)
    text = HINGLISH_DAY_PATTERN.sub(lambda match: HINGLISH_DAY_WORDS[match[1].lower()], text)
    text = BAJE_PATTERN.sub(r"\1", text)
    text = MORNING_PATTERN.sub(r"\1 am", text)
    text = EVENING_PATTERN.sub(r"\2 pm", text)
    if now.hour < LATE_NIGHT_END_HOUR:
        text = TOMORROW_PATTERN.sub("today", text)
    return text


def parse_due(due: str, now: datetime) -> Due | None:
    """Turn "Saturday" or "Friday 5pm" into a moment (past ones too), or None if vague."""
    text = to_plain_english(due, now)
    parser = DateDataParser(
        languages=["en"],
        settings={
            "RELATIVE_BASE": now.replace(tzinfo=None),
            "PREFER_DATES_FROM": "future",
            "RETURN_TIME_AS_PERIOD": True,
        },
    )
    parsed = parser.get_date_data(text)
    # "next week" or "November" name no single day, so they get no date.
    if parsed.date_obj is None or parsed.period not in {*TIMED_PERIODS, DAY_PERIOD}:
        return None
    has_time = parsed.period in TIMED_PERIODS or EXPLICIT_TIME_PATTERN.search(text) is not None
    moment = parsed.date_obj
    if not has_time:
        moment = datetime.combine(moment.date(), DEFAULT_DUE_TIME)
    return Due(moment=moment.replace(tzinfo=now.tzinfo), has_time=has_time)


def resolve_due(due: str, now: datetime) -> datetime | None:
    """Like parse_due, but None for a day already gone or an exact time already past."""
    parsed = parse_due(due, now)
    if parsed is None:
        return None
    moment = parsed.moment
    # "today 6 pm" said at 9 pm would only fire straight away.
    if moment.date() < now.date() or (parsed.has_time and moment < now):
        return None
    return moment


def repeat_from_match(pattern_rule: str | None, match: re.Match[str]) -> str:
    """The stored rule for one matched repeat phrase."""
    if pattern_rule == "days":
        return weekly_on(PLAIN_DAYS_PATTERN.findall(match[1]))
    if pattern_rule is not None:
        return pattern_rule
    amount = int(match[1])
    unit = "h" if match[2].lower().startswith("h") else "m"
    return f"{EVERY_PREFIX}{amount}{unit}"


def weekly_on(day_words: list[str]) -> str:
    """The weekly rule for day words: ["Mondays", "thu"] -> "weekly:mon,thu"."""
    days = sorted({DAY_NAMES.index(word.lower()[:3]) for word in day_words})
    return WEEKLY_ON_PREFIX + ",".join(DAY_NAMES[day] for day in days)


def split_repeat(text: str) -> tuple[str | None, str]:
    """Find a repeat phrase in text: "every day at 8am" -> ("daily", "at 8am")."""
    for pattern, pattern_rule in REPEAT_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        rule = repeat_from_match(pattern_rule, match)
        rest = (text[: match.start()] + " " + text[match.end() :]).strip()
        check_repeat(rule)
        return rule, LEFTOVER_WORDS.sub("", rest).strip()
    return None, text


def parse_repeat(text: str) -> str:
    """Read the repeat field ("daily", "every weekday", "mon, thu"), or raise RepeatError."""
    rule, _ = split_repeat(text)
    if rule is not None:
        return rule
    day_words = PLAIN_DAYS_PATTERN.findall(text)
    if day_words:
        return weekly_on(day_words)
    raise RepeatError(
        f"cannot repeat {text!r}. Use daily, weekdays, weekends, weekly, days like "
        "'mon, thu', or 'every 2 hours'."
    )


def repeat_interval(rule: str) -> timedelta | None:
    """The fixed gap of an "every:2h" rule, or None for day-based rules."""
    if not rule.startswith(EVERY_PREFIX):
        return None
    amount = int(rule[len(EVERY_PREFIX) : -1])
    return timedelta(hours=amount) if rule.endswith("h") else timedelta(minutes=amount)


def check_repeat(rule: str) -> None:
    """Refuse repeats so short they would be spam."""
    interval = repeat_interval(rule)
    if interval is not None and interval < MIN_REPEAT_INTERVAL:
        raise RepeatError("repeats must be at least 15 minutes apart.")


def allowed_days(rule: str) -> set[int] | None:
    """The weekdays (0 = Monday) a day-based rule fires on; None = any day."""
    if rule == WEEKDAYS:
        return {0, 1, 2, 3, 4}
    if rule == WEEKENDS:
        return {5, 6}
    if rule.startswith(WEEKLY_ON_PREFIX):
        return {DAY_NAMES.index(name) for name in rule[len(WEEKLY_ON_PREFIX) :].split(",")}
    return None


def step(rule: str) -> timedelta:
    """How far to move to find the next candidate time."""
    if rule == WEEKLY:
        return timedelta(weeks=1)
    return repeat_interval(rule) or timedelta(days=1)


def fires_on(rule: str, moment: datetime) -> bool:
    """Whether a day-based rule fires on the moment's weekday."""
    days = allowed_days(rule)
    return days is None or moment.weekday() in days


def next_occurrence(rule: str, after: datetime, now: datetime) -> datetime:
    """The first time after `after` (and after now) that the rule fires, same time of day.

    `after` must be in the owner's timezone: adding a day then keeps the clock time.
    Missed occurrences (worker was off) are skipped, never sent in a burst.
    """
    candidate = after + step(rule)
    while candidate <= now or not fires_on(rule, candidate):
        candidate += step(rule)
    return candidate


def first_occurrence(rule: str, candidate: datetime, now: datetime) -> datetime:
    """The first firing of a new repeating schedule: the candidate if it fits, else the next."""
    if candidate > now and fires_on(rule, candidate):
        return candidate
    return next_occurrence(rule, candidate, now)


def describe_repeat(rule: str) -> str:
    """A rule in words: "every day", "every Mon, Thu", "every 2 hours"."""
    interval = repeat_interval(rule)
    if interval is not None:
        hours, minutes = divmod(int(interval.total_seconds()) // 60, 60)
        if minutes:
            return f"every {int(interval.total_seconds()) // 60} minutes"
        return "every hour" if hours == 1 else f"every {hours} hours"
    if rule.startswith(WEEKLY_ON_PREFIX):
        days = rule[len(WEEKLY_ON_PREFIX) :].split(",")
        return "every " + ", ".join(day.capitalize() for day in days)
    names = {DAILY: "every day", WEEKDAYS: "every weekday", WEEKENDS: "every weekend"}
    return names.get(rule, "every week")


def format_spoken_time(moment: datetime) -> str:
    """A time as people say it, e.g. "Fri 13 Nov, 06:00 PM" (pass it in local time)."""
    return moment.strftime(SPOKEN_TIME_FORMAT)


def format_spoken_day(day: date) -> str:
    """A day as people say it, e.g. "Sat 14 Nov"."""
    return day.strftime(SPOKEN_DAY_FORMAT)
