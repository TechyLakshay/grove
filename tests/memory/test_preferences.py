"""Tests for the owner-editable `user.md` file: "About me" plus learned preferences."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from grove.memory.preferences import (
    Preference,
    PreferenceProfile,
    UserFile,
    about_me_for_prompt,
    apply_preference,
    parse_user_file,
    render_user_file,
)

TODAY = date(2026, 11, 11)
LAST_WEEK = date(2026, 11, 4)


def make_preference(key: str, value: str, confidence: float = 0.8) -> Preference:
    """A preference learned today."""
    return Preference(key=key, value=value, confidence=confidence, updated_on=TODAY)


def test_file_round_trip_keeps_everything() -> None:
    """Writing a profile and reading it back gives the same profile."""
    profile = PreferenceProfile(
        about_me="- Name: Test Owner",
        current=[make_preference("reply_length", "short")],
        history=[Preference(key="reply_length", value="detailed", updated_on=LAST_WEEK)],
    )

    assert parse_user_file(render_user_file(profile)) == profile


def test_hand_written_lines_are_understood() -> None:
    """The owner can write plain lines; notes and headings are ignored."""
    text = "# Learned preferences\nSome note.\n- Favourite Drink: green tea\n- diet: vegetarian\n"

    profile = parse_user_file(text)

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


async def test_user_file_saves_and_forgets(tmp_path: Path) -> None:
    """Preferences are saved to disk, and forgetting removes them and their history."""
    user_file = UserFile(tmp_path)
    await user_file.upsert(make_preference("reply_length", "detailed"))
    await user_file.upsert(make_preference("reply_length", "short"))

    assert "reply_length: short" in user_file.path.read_text(encoding="utf-8")
    assert await user_file.forget("Reply Length")
    profile = await user_file.load()
    assert (profile.current, profile.history) == ([], [])
    assert not await user_file.forget("reply_length")


async def test_missing_file_means_no_preferences(tmp_path: Path) -> None:
    """Before anything is learned there is no file, and that is fine."""
    assert await UserFile(tmp_path / "new_folder").load() == PreferenceProfile()


async def test_about_me_survives_grove_writing_preferences(tmp_path: Path) -> None:
    """Grove rewrites only the learned part; the owner's own text stays exactly as written."""
    user_file = UserFile(tmp_path)
    about_me = "- Name: Test Owner\n\nI like **short** replies.\n- Call me: boss"
    user_file.path.write_text(f"# About me\n\n{about_me}\n", encoding="utf-8")

    await user_file.upsert(make_preference("favourite_drink", "tea"))

    profile = await user_file.load()
    assert profile.about_me == about_me
    assert [(item.key, item.value) for item in profile.current] == [("favourite_drink", "tea")]


async def test_old_preferences_file_is_moved_into_user_md(tmp_path: Path) -> None:
    """On first start, preferences from preferences.md move to user.md; the old file is kept."""
    old_file = tmp_path / "preferences.md"
    old_file.write_text("# Preferences\n- favourite_drink: chai\n", encoding="utf-8")
    user_file = UserFile(tmp_path)

    await user_file.create_if_missing()

    profile = await user_file.load()
    assert profile.find("favourite_drink").value == "chai"
    assert "# About me" in user_file.path.read_text(encoding="utf-8")
    assert not old_file.exists()
    assert (tmp_path / "preferences.md.migrated").exists()


async def test_existing_user_md_is_left_alone(tmp_path: Path) -> None:
    """Creating the file never overwrites one the owner already has."""
    user_file = UserFile(tmp_path)
    user_file.path.write_text("# About me\n\n- Name: Test Owner\n", encoding="utf-8")

    await user_file.create_if_missing()

    assert user_file.path.read_text(encoding="utf-8") == "# About me\n\n- Name: Test Owner\n"


def test_about_me_for_prompt_skips_comments_and_empty_template() -> None:
    """Comments are hidden from the model, and an unfilled template adds nothing."""
    untouched = parse_user_file(render_user_file(PreferenceProfile()))
    filled = PreferenceProfile(about_me="<!-- my note -->\n- Name: Test Owner")

    assert about_me_for_prompt(untouched) is None
    assert about_me_for_prompt(filled) == "- Name: Test Owner"
