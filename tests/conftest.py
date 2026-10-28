"""Shared pytest fixtures."""

import pytest

from grove.core.config import Settings


@pytest.fixture(autouse=True)
def clear_grove_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove Grove's settings variables so tests never depend on the machine they run on.

    Args:
        monkeypatch: Pytest helper that restores the environment after each test.
    """
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
