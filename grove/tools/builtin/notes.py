"""Notes tool: lets the agent write a note to grove_data/notes.md, with the owner's approval.

This is Grove's first write tool. It is deliberately harmless (it only adds a line to a file
the owner can read and edit), so the approval flow can be tried safely.
"""

import asyncio
from pathlib import Path

from pydantic import BaseModel, Field

from grove.core.config import Clock
from grove.core.database import ToolAccess
from grove.memory.preferences import write_atomically
from grove.tools.registry import Tool

NOTES_FILE_NAME = "notes.md"
NOTES_TITLE = "# Notes\n\nNotes Grove saved for you, newest last. Edit or delete freely.\n"
NOTE_TIME_FORMAT = "%Y-%m-%d %H:%M"
MAX_NOTE_LENGTH = 2000
SAVED_REPLY = "Saved the note to notes.md."
SAVE_NOTE_DESCRIPTION = (
    "Save a short note for the owner to the notes file, e.g. when they say 'note this down' "
    "or 'remember to write this'. The owner is asked to approve it first."
)


class SaveNoteInput(BaseModel):
    """What the model passes to the save note tool."""

    text: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH, description="The note to save.")


class NotesFile:
    """Appends notes to notes.md. The only writer of that file."""

    def __init__(self, data_folder: Path, clock: Clock) -> None:
        """Use notes.md inside the given data folder, stamping notes with the owner's time."""
        self.path = data_folder / NOTES_FILE_NAME
        self._clock = clock
        # Two approved notes could be saved at once; the lock keeps both.
        self._write_lock = asyncio.Lock()

    async def add(self, text: str) -> None:
        """Add one note at the end of the file, creating the file if needed."""
        line = f"- {self._clock.now():{NOTE_TIME_FORMAT}} — {' '.join(text.split())}\n"
        async with self._write_lock:
            current = await asyncio.to_thread(self._read)
            await asyncio.to_thread(write_atomically, self.path, current + line)

    def _read(self) -> str:
        """Return the file's text, or the title for a new file."""
        if not self.path.exists():
            return NOTES_TITLE + "\n"
        return self.path.read_text(encoding="utf-8")


def build_notes_tools(notes_file: NotesFile) -> list[Tool]:
    """Create the notes tool."""

    async def save_note(note: SaveNoteInput) -> str:
        """Save the note and confirm."""
        await notes_file.add(note.text)
        return SAVED_REPLY

    return [
        Tool(
            name="save_note",
            description=SAVE_NOTE_DESCRIPTION,
            input_model=SaveNoteInput,
            access=ToolAccess.WRITE,
            run=save_note,
            approval_summary=lambda note: f"Save a note: {note.text}",
        ),
    ]
