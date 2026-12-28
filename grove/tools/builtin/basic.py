"""Small built-in tools that need nothing outside Grove."""

from typing import Literal

from pydantic import BaseModel, Field

from grove.core.config import Clock
from grove.core.database import ToolAccess
from grove.memory.preferences import (
    MAX_SETUP_ANSWER_LENGTH,
    SAVE_ABOUT_ME_TOOL,
    SETUP_TOPICS,
    UserFile,
)
from grove.tools.registry import Tool

CURRENT_TIME_FORMAT = "%A, %Y-%m-%d, %I:%M %p %Z"


class NoInput(BaseModel):
    """For tools that need no input."""


class AboutMeInput(BaseModel):
    """The owner's answer to one setup question."""

    topic: Literal[tuple(SETUP_TOPICS)]
    answer: str = Field(min_length=1, max_length=MAX_SETUP_ANSWER_LENGTH)


def build_profile_tool(user_file: UserFile) -> Tool:
    """The tool that writes the owner's setup answers into user.md."""

    async def save_about_me(tool_input: AboutMeInput) -> str:
        """Save one answer under its topic."""
        await user_file.save_setup_answer(tool_input.topic, tool_input.answer)
        return f"Saved under {SETUP_TOPICS[tool_input.topic]!r}."

    return Tool(
        name=SAVE_ABOUT_ME_TOOL,
        description=(
            "Save the owner's answer to a setup question in their profile, replacing what that "
            "topic said before. Short and in the first person, e.g. 'I work at Infosys on SAP.'"
        ),
        input_model=AboutMeInput,
        access=ToolAccess.INTERNAL,
        run=save_about_me,
    )


def build_basic_tools(clock: Clock) -> list[Tool]:
    """Create the built-in tools, using the owner's clock."""

    # Async only because every tool function must be awaitable; it does not wait on anything.
    async def current_time(_: NoInput) -> str:
        """Return the exact date and time where the owner is."""
        return clock.now().strftime(CURRENT_TIME_FORMAT)

    return [
        Tool(
            name="current_time",
            description="Get the exact current date and time where the owner is.",
            input_model=NoInput,
            access=ToolAccess.READ,
            run=current_time,
        ),
    ]
