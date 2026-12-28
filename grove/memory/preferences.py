"""The owner's profile, kept in `user.md`: their own "About me" plus preferences Grove learns.

Example `grove_data/user.md`:

    # About me

    - Name: Lakshay. Call me Lakshay or "sir".

    # Learned preferences

    Grove keeps this section up to date. Fix or delete lines freely, one preference per line.

    - reply_length: short (confidence 0.9, 2026-11-11)

    ## History

    - reply_length: detailed (confidence 0.7, 2026-11-01)

The owner writes "About me". Grove rewrites the "Learned preferences" part, and adds a section to
"About me" only when the owner answers one of its setup questions.
"""

import asyncio
import os
import re
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

USER_FILE_NAME = "user.md"
# The file used before user.md; moved into user.md once, then kept as a backup.
OLD_PREFERENCES_FILE_NAME = "preferences.md"
OLD_FILE_BACKUP_SUFFIX = ".migrated"
ABOUT_ME_HEADING = "# About me"
ABOUT_ME_TEMPLATE = """<!-- Written by you. Grove only adds your answers to its setup questions. -->

- Name:
- What Grove should call you:
- Language:
- Location and timezone:
- Work:
- What you want from Grove:"""
LEARNED_HEADING = "# Learned preferences"
LEARNED_INTRO = (
    "Grove keeps this section up to date. Fix or delete lines freely, one preference per line."
)
HISTORY_HEADING = "## History"
# An owner who writes a line by hand is certain about it.
HAND_WRITTEN_CONFIDENCE = 1.0

# The setup interview: what Grove asks about, and the heading each answer gets in "About me".
SETUP_TOPICS = {
    "work": "Work and projects",
    "goals": "Goals",
    "people": "People who matter",
    "routine": "Daily routine",
    "health": "Food and health",
    "pressure": "On my mind right now",
}
MAX_SETUP_ANSWER_LENGTH = 500
SAVE_ABOUT_ME_TOOL = "save_about_me"
# What the /setup command and the web button send as the owner's message.
SETUP_REQUEST = "Let's do the setup: ask me your questions, so you get to know me."
SETUP_GUIDE = """## Getting to know your owner

Your owner started the setup. Topics still open: {topics}.

- Ask about one topic at a time, in one short friendly question. With the first question, say that
  they can skip any of it.
- When they answer, call save_about_me first, with only what they said, then ask about the next
  topic in the same reply. If they skip a topic, go on without saving.
- Don't ask what their "About me" text above already answers.
- If they ask for something else, help with that and leave the setup.
- After the last topic, thank them in one sentence and say they can change the answers on the
  Memories page."""

# "- key: value" with an optional "(confidence 0.9, 2026-11-11)" at the end.
PREFERENCE_LINE = re.compile(
    r"^- (?P<key>[^:]+):\s*(?P<value>.*?)"
    r"(?:\s*\(confidence (?P<confidence>[0-9.]+), (?P<date>\d{4}-\d{2}-\d{2})\))?\s*$"
)
NOT_KEY_CHARACTERS = re.compile(r"[^a-z0-9]+")
HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def normalize_key(key: str) -> str:
    """Turn "Reply Length" or "reply-length" into "reply_length", so keys match."""
    return NOT_KEY_CHARACTERS.sub("_", key.lower()).strip("_")


class Preference(BaseModel):
    """One thing the owner prefers, e.g. reply_length = short."""

    model_config = ConfigDict(frozen=True)

    key: str = Field(min_length=1)
    value: str = Field(min_length=1)
    confidence: float = Field(default=HAND_WRITTEN_CONFIDENCE, ge=0, le=1)
    updated_on: date | None = None

    @field_validator("key")
    @classmethod
    def normalize(cls, key: str) -> str:
        """Store every key in one form, and reject keys with no letters or digits."""
        normalized = normalize_key(key)
        if not normalized:
            raise ValueError(f"preference key {key!r} has no letters or digits")
        return normalized


class PreferenceProfile(BaseModel):
    """The owner's "About me" text, current preferences, and the old values they replaced."""

    about_me: str = ""
    current: list[Preference] = Field(default_factory=list)
    history: list[Preference] = Field(default_factory=list)

    def find(self, key: str) -> Preference | None:
        """Return the current preference with this key, if there is one."""
        return next((item for item in self.current if item.key == key), None)


def parse_line(line: str) -> Preference | None:
    """Read one "- key: value" line, or return None if the line is not a preference."""
    match = PREFERENCE_LINE.match(line.strip())
    if match is None or not match["value"] or not normalize_key(match["key"]):
        return None
    confidence = float(match["confidence"]) if match["confidence"] else HAND_WRITTEN_CONFIDENCE
    updated_on = date.fromisoformat(match["date"]) if match["date"] else None
    return Preference(
        key=match["key"],
        value=match["value"],
        confidence=min(confidence, 1.0),
        updated_on=updated_on,
    )


def parse_preferences(text: str) -> PreferenceProfile:
    """Read preference lines and their history. Other lines (notes, headings) are skipped."""
    profile = PreferenceProfile()
    in_history = False
    for line in text.splitlines():
        if line.strip().lower() == HISTORY_HEADING.lower():
            in_history = True
            continue
        preference = parse_line(line)
        if preference is None:
            continue
        target = profile.history if in_history else profile.current
        target.append(preference)
    return profile


def split_user_file(text: str) -> tuple[str, str]:
    """Split user.md into the owner's "About me" text and the learned preferences part."""
    lines = text.splitlines()
    headings = [line.strip().lower() for line in lines]
    learned_start = (
        headings.index(LEARNED_HEADING.lower())
        if LEARNED_HEADING.lower() in headings
        else len(lines)
    )
    about_lines = lines[:learned_start]
    if about_lines and about_lines[0].strip().lower() == ABOUT_ME_HEADING.lower():
        about_lines = about_lines[1:]
    learned_lines = lines[learned_start + 1 :]
    return "\n".join(about_lines).strip(), "\n".join(learned_lines)


def parse_user_file(text: str) -> PreferenceProfile:
    """Read the whole of user.md."""
    about_me, learned_text = split_user_file(text)
    return parse_preferences(learned_text).model_copy(update={"about_me": about_me})


def format_line(preference: Preference) -> str:
    """Write one preference as a Markdown list line."""
    line = f"- {preference.key}: {preference.value}"
    if preference.updated_on is None:
        return line
    return f"{line} (confidence {preference.confidence:.1f}, {preference.updated_on.isoformat()})"


def render_user_file(profile: PreferenceProfile) -> str:
    """Write the whole profile as Markdown, with the owner's "About me" text unchanged."""
    about_me = profile.about_me or ABOUT_ME_TEMPLATE
    lines = [ABOUT_ME_HEADING, "", about_me, "", LEARNED_HEADING, "", LEARNED_INTRO, ""]
    lines += [format_line(preference) for preference in profile.current]
    if profile.history:
        lines += ["", HISTORY_HEADING, ""]
        lines += [format_line(preference) for preference in profile.history]
    return "\n".join(lines) + "\n"


def about_me_for_prompt(profile: PreferenceProfile) -> str | None:
    """The owner's "About me" text without HTML comments, or None if they wrote nothing."""
    text = HTML_COMMENT.sub("", profile.about_me).strip()
    empty_template = HTML_COMMENT.sub("", ABOUT_ME_TEMPLATE).strip()
    # An untouched template only has empty "- Name:" lines; that tells the model nothing.
    if not text or text == empty_template:
        return None
    return text


def with_about_section(about_me: str, heading: str, text: str) -> str:
    """The "About me" text with this section added, or replaced if it was there already."""
    start = f"## {heading}"
    kept = [
        part.strip()
        for part in re.split(r"^(?=## )", about_me, flags=re.MULTILINE)
        if part.strip() and part.splitlines()[0].strip() != start
    ]
    return "\n\n".join([*kept, f"{start}\n\n{text}"])


def setup_section(owner_messages: Sequence[str], profile: PreferenceProfile) -> str | None:
    """How to run the setup, while the owner is in the middle of it; None otherwise."""
    if SETUP_REQUEST not in owner_messages:
        return None
    headings = {line.strip() for line in profile.about_me.splitlines()}
    topics = [name for name, title in SETUP_TOPICS.items() if f"## {title}" not in headings]
    if not topics and owner_messages[-1] != SETUP_REQUEST:
        return None
    return SETUP_GUIDE.format(topics=", ".join(topics) or "none, so ask what has changed")


def apply_preference(profile: PreferenceProfile, new: Preference) -> PreferenceProfile:
    """Add or update a preference; a replaced value moves to history instead of being lost."""
    old = profile.find(new.key)
    others = [item for item in profile.current if item.key != new.key]
    if old is None:
        return profile.model_copy(update={"current": [*others, new]})
    if old.value.lower() == new.value.lower():
        # Same value said again: keep it, with the newer date and the higher confidence.
        confidence = max(old.confidence, new.confidence)
        refreshed = new.model_copy(update={"value": old.value, "confidence": confidence})
        return profile.model_copy(update={"current": [*others, refreshed]})
    return profile.model_copy(
        update={"current": [*others, new], "history": [*profile.history, old]}
    )


def remove_preference(profile: PreferenceProfile, key: str) -> PreferenceProfile:
    """Drop a preference and its history completely, as the owner asked to forget it."""
    return profile.model_copy(
        update={
            "current": [item for item in profile.current if item.key != key],
            "history": [item for item in profile.history if item.key != key],
        }
    )


def write_atomically(path: Path, text: str) -> None:
    """Write to a temporary file, then swap it in, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f"{path.name}.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    os.replace(temporary_path, path)


def create_user_file(data_folder: Path) -> None:
    """Create user.md if it is missing, moving in the preferences from an old preferences.md."""
    user_path = data_folder / USER_FILE_NAME
    if user_path.exists():
        return
    old_path = data_folder / OLD_PREFERENCES_FILE_NAME
    profile = PreferenceProfile()
    if old_path.exists():
        profile = parse_preferences(old_path.read_text(encoding="utf-8"))
    write_atomically(user_path, render_user_file(profile))
    if old_path.exists():
        # Kept as a backup rather than deleted, in case the owner wants to check the move.
        os.replace(old_path, old_path.with_name(old_path.name + OLD_FILE_BACKUP_SUFFIX))


class UserFile:
    """Loads and saves `user.md`. Grove's only writer of that file."""

    def __init__(self, data_folder: Path) -> None:
        """Use `user.md` inside the given data folder."""
        self.data_folder = data_folder
        self.path = data_folder / USER_FILE_NAME
        # Two background extractions could finish together; the lock stops them
        # from overwriting each other's changes.
        self._write_lock = asyncio.Lock()

    async def create_if_missing(self) -> None:
        """Make sure user.md exists, so the owner has a file to fill in."""
        await asyncio.to_thread(create_user_file, self.data_folder)

    async def load(self) -> PreferenceProfile:
        """Read the profile; a missing file means nothing is known yet."""
        if not self.path.exists():
            return PreferenceProfile()
        text = await asyncio.to_thread(self.path.read_text, encoding="utf-8")
        return parse_user_file(text)

    async def set_about_me(self, about_me: str) -> PreferenceProfile:
        """Replace the owner's own "About me" text (only the owner does this, e.g. on the web)."""
        async with self._write_lock:
            profile = (await self.load()).model_copy(update={"about_me": about_me.strip()})
            await asyncio.to_thread(write_atomically, self.path, render_user_file(profile))
            return profile

    async def save_setup_answer(self, topic: str, answer: str) -> None:
        """Put the owner's answer to a setup question under its heading in "About me"."""
        async with self._write_lock:
            profile = await self.load()
            # A line starting with "#" would be read as a heading, even as the end of "About me".
            text = "\n".join(line.lstrip("# ") for line in answer.strip().splitlines())
            about_me = with_about_section(
                profile.about_me or ABOUT_ME_TEMPLATE, SETUP_TOPICS[topic], text
            )
            updated = profile.model_copy(update={"about_me": about_me})
            await asyncio.to_thread(write_atomically, self.path, render_user_file(updated))

    async def upsert(self, preference: Preference) -> None:
        """Save a new or changed preference."""
        async with self._write_lock:
            profile = apply_preference(await self.load(), preference)
            await asyncio.to_thread(write_atomically, self.path, render_user_file(profile))

    async def forget(self, key: str) -> bool:
        """Remove a preference; return False if there was nothing with that key."""
        normalized_key = normalize_key(key)
        async with self._write_lock:
            profile = await self.load()
            if profile.find(normalized_key) is None:
                return False
            updated = remove_preference(profile, normalized_key)
            await asyncio.to_thread(write_atomically, self.path, render_user_file(updated))
            return True
