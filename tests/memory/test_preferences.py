"""Tests for the owner-editable `preferences.md` file."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from grove.memory.preferences import (
    Preference,
    PreferenceFile,
    PreferenceProfile,
    apply_preference,
    parse_preferences,
    render_preferences,
)

TODAY = date(2026, 11, 11)
LAST_WEEK = date(2026, 11, 4)


def make_preference(key: str, value: str, confidence: float = 0.8) -> Preference:
    """A preference learned today."""
    return Preference(key=key, value=value, confidence=confidence, updated_on=TODAY)


def test_file_round_trip_keeps_everything() -> None:
    """Writing a profile and reading it back gives the same profile."""
    profile = PreferenceProfile(
        current=[make_preference("reply_length", "short")],
        history=[Preference(key="reply_length", value="detailed", updated_on=LAST_WEEK)],
    )

    assert parse_preferences(render_preferences(profile)) == profile


def test_hand_written_lines_are_understood() -> None:
    """The owner can write plain lines; notes and headings are ignored."""
    text = "# Preferences\nSome note.\n- Favourite Drink: green tea\n- diet: vegetarian\n"

    profile = parse_preferences(text)

    assert [(item.key, item.value) for item in profile.current] == [
        ("favourite_drink", "green tea"),
        ("diet", "vegetarian"),
    ]
    assert all(item.confidence == 1.0 for item in profile.current)


def test_changed_value_moves_old_one_to_history() -> None:
    """A new value replaces the old one, and the old one is kept in history."""
    profile = PreferenceProfile(current=[make_preference("reply_length", "detailed")])

    updated = apply_preference(profile, make_preference("reply_length", "short"))

    assert [item.value for item in updated.current] == ["short"]
    assert [item.value for item in updated.history] == ["detailed"]


def test_same_value_again_only_raises_confidence() -> None:
    """Repeating a known preference does not create history."""
    profile = PreferenceProfile(current=[make_preference("diet", "vegetarian", confidence=0.6)])

    updated = apply_preference(profile, make_preference("diet", "Vegetarian", confidence=0.9))

    assert updated.current == [make_preference("diet", "vegetarian", confidence=0.9)]
    assert updated.history == []


def test_keys_are_normalized() -> None:
    """Different spellings of a key mean the same preference."""
    assert Preference(key="Reply-Length ", value="short").key == "reply_length"


def test_key_without_letters_is_rejected() -> None:
    """A key made only of symbols is invalid."""
    with pytest.raises(ValidationError):
        Preference(key="!!!", value="short")


async def test_preference_file_saves_and_forgets(tmp_path: Path) -> None:
    """Preferences are saved to disk, and forgetting removes them and their history."""
    preference_file = PreferenceFile(tmp_path)
    await preference_file.upsert(make_preference("reply_length", "detailed"))
    await preference_file.upsert(make_preference("reply_length", "short"))

    assert "reply_length: short" in preference_file.path.read_text(encoding="utf-8")
    assert await preference_file.forget("Reply Length")
    assert await preference_file.load() == PreferenceProfile()
    assert not await preference_file.forget("reply_length")


async def test_missing_file_means_no_preferences(tmp_path: Path) -> None:
    """Before anything is learned there is no file, and that is fine."""
    assert await PreferenceFile(tmp_path / "new_folder").load() == PreferenceProfile()
