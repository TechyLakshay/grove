"""Small built-in tools that need nothing outside Grove."""

from pydantic import BaseModel

from grove.core.config import Clock
from grove.core.database import ToolAccess
from grove.tools.registry import Tool

CURRENT_TIME_FORMAT = "%A, %Y-%m-%d, %I:%M %p %Z"


class NoInput(BaseModel):
    """For tools that need no input."""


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
