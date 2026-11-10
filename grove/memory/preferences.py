"""The owner's preference profile, kept in a Markdown file the owner can read and edit.

Example `grove_data/preferences.md`:

    # Preferences
    - reply_length: short (confidence 0.9, 2026-11-11)

    ## History
    - reply_length: detailed (confidence 0.7, 2026-11-01)
"""

import asyncio
import os
import re
from datetime import date
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

PREFERENCES_FILE_NAME = "preferences.md"
TITLE = "# Preferences"
INTRO = "What Grove knows about how its owner likes things. Edit freely, one preference per line."
HISTORY_HEADING = "## History"
# An owner who writes a line by hand is certain about it.
HAND_WRITTEN_CONFIDENCE = 1.0

# "- key: value" with an optional "(confidence 0.9, 2026-11-11)" at the end.
PREFERENCE_LINE = re.compile(
    r"^- (?P<key>[^:]+):\s*(?P<value>.*?)"
    r"(?:\s*\(confidence (?P<confidence>[0-9.]+), (?P<date>\d{4}-\d{2}-\d{2})\))?\s*$"
)
NOT_KEY_CHARACTERS = re.compile(r"[^a-z0-9]+")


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
    """All current preferences, plus the old values they replaced."""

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
    """Read the whole file. Lines that are not preferences (notes, headings) are skipped."""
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


def format_line(preference: Preference) -> str:
    """Write one preference as a Markdown list line."""
    line = f"- {preference.key}: {preference.value}"
    if preference.updated_on is None:
        return line
    return f"{line} (confidence {preference.confidence:.1f}, {preference.updated_on.isoformat()})"


def render_preferences(profile: PreferenceProfile) -> str:
    """Write the whole profile as Markdown."""
    lines = [TITLE, "", INTRO, ""]
    lines += [format_line(preference) for preference in profile.current]
    if profile.history:
        lines += ["", HISTORY_HEADING, ""]
        lines += [format_line(preference) for preference in profile.history]
    return "\n".join(lines) + "\n"


def apply_preference(profile: PreferenceProfile, new: Preference) -> PreferenceProfile:
    """Add or update a preference; a replaced value moves to history instead of being lost."""
    old = profile.find(new.key)
    others = [item for item in profile.current if item.key != new.key]
    if old is None:
        return PreferenceProfile(current=[*others, new], history=profile.history)
    if old.value.lower() == new.value.lower():
        # Same value said again: keep it, with the newer date and the higher confidence.
        confidence = max(old.confidence, new.confidence)
        refreshed = new.model_copy(update={"value": old.value, "confidence": confidence})
        return PreferenceProfile(current=[*others, refreshed], history=profile.history)
    return PreferenceProfile(current=[*others, new], history=[*profile.history, old])


def remove_preference(profile: PreferenceProfile, key: str) -> PreferenceProfile:
    """Drop a preference and its history completely, as the owner asked to forget it."""
    return PreferenceProfile(
        current=[item for item in profile.current if item.key != key],
        history=[item for item in profile.history if item.key != key],
    )


def write_atomically(path: Path, text: str) -> None:
    """Write to a temporary file, then swap it in, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f"{path.name}.tmp")
    temporary_path.write_text(text, encoding="utf-8")
    os.replace(temporary_path, path)


class PreferenceFile:
    """Loads and saves `preferences.md`. Grove's only writer of that file."""

    def __init__(self, data_folder: Path) -> None:
        """Use `preferences.md` inside the given data folder."""
        self.path = data_folder / PREFERENCES_FILE_NAME
        # Two background extractions could finish together; the lock stops them
        # from overwriting each other's changes.
        self._write_lock = asyncio.Lock()

    async def load(self) -> PreferenceProfile:
        """Read the profile; a missing file means no preferences yet."""
        if not self.path.exists():
            return PreferenceProfile()
        text = await asyncio.to_thread(self.path.read_text, encoding="utf-8")
        return parse_preferences(text)

    async def upsert(self, preference: Preference) -> None:
        """Save a new or changed preference."""
        async with self._write_lock:
            profile = apply_preference(await self.load(), preference)
            await asyncio.to_thread(write_atomically, self.path, render_preferences(profile))

    async def forget(self, key: str) -> bool:
        """Remove a preference; return False if there was nothing with that key."""
        normalized_key = normalize_key(key)
        async with self._write_lock:
            profile = await self.load()
            if profile.find(normalized_key) is None:
                return False
            updated = remove_preference(profile, normalized_key)
            await asyncio.to_thread(write_atomically, self.path, render_preferences(updated))
            return True
