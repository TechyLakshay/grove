"""ApprovalStore: requests to run write tools, and the owner's decisions on them.

When the agent wants to change something (send, save, buy), its run pauses and a row is saved
here. The owner approves or rejects it (e.g. with Telegram buttons), and the run resumes. A
request can be decided only once, so a double tap or a retry can never run an action twice.

The owner can also pick "Always allow" for a tool; AlwaysAllowedFile remembers those tools, and
the agent then runs them without asking (they are still written to the audit log).
"""

import asyncio
from datetime import timedelta
from pathlib import Path

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Approval, ApprovalStatus
from grove.memory.preferences import write_atomically

# An old request may no longer make sense ("book the 5 pm slot" two days later).
APPROVAL_LIFETIME = timedelta(hours=24)
APPROVAL_LIST_LIMIT = 50
ALWAYS_ALLOWED_FILE_NAME = "always_allowed.json"


class ApprovalNotPendingError(Exception):
    """The request was already decided, has expired, or does not exist."""


class AlwaysAllowedTools(BaseModel):
    """The tools the owner chose "Always allow" for, kept in grove_data/always_allowed.json."""

    tools: list[str] = []


class AlwaysAllowedFile:
    """Reads and changes the owner's list of tools that run without asking.

    The owner can read or edit the file by hand; a broken file counts as an empty list, so a
    mistake in it makes Grove ask more, never less.
    """

    def __init__(self, data_folder: Path) -> None:
        """Use always_allowed.json in the owner's data folder."""
        self.path = data_folder / ALWAYS_ALLOWED_FILE_NAME
        self._write_lock = asyncio.Lock()

    async def tool_names(self) -> set[str]:
        """The names of the tools that run without asking."""
        return set((await self._load()).tools)

    async def allow(self, tool_name: str) -> None:
        """Let this tool run without asking from now on."""
        async with self._write_lock:
            names = await self.tool_names()
            await self._save(names | {tool_name})

    async def revoke(self, tool_name: str) -> None:
        """Ask for this tool again before it runs."""
        async with self._write_lock:
            names = await self.tool_names()
            await self._save(names - {tool_name})

    async def _load(self) -> AlwaysAllowedTools:
        """The saved list, or an empty one if there is no file or it is broken."""
        if not self.path.exists():
            return AlwaysAllowedTools()
        text = await asyncio.to_thread(self.path.read_text, encoding="utf-8")
        try:
            return AlwaysAllowedTools.model_validate_json(text)
        except ValidationError:
            return AlwaysAllowedTools()

    async def _save(self, names: set[str]) -> None:
        """Write the list sorted, so the file is easy to read (temporary file, then swap)."""
        text = AlwaysAllowedTools(tools=sorted(names)).model_dump_json(indent=2)
        await asyncio.to_thread(write_atomically, self.path, text)


class ApprovalStore:
    """Saves approval requests and records the owner's decision on each one exactly once."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        """Use the given database, and the clock to tell when a request has expired."""
        self._session_factory = session_factory
        self._clock = clock

    async def request(
        self,
        run_id: str,
        action_key: str,
        conversation_id: int,
        tool_name: str,
        arguments: dict[str, object],
        summary: str,
    ) -> Approval:
        """Save a request, or return the existing one if this action was already saved."""
        async with self._session_factory() as session:
            existing = await session.scalar(
                select(Approval).where(Approval.action_key == action_key)
            )
            if existing is not None:
                return existing
            approval = Approval(
                run_id=run_id,
                action_key=action_key,
                conversation_id=conversation_id,
                tool_name=tool_name,
                arguments=arguments,
                summary=summary,
            )
            session.add(approval)
            await session.commit()
            return approval

    async def latest(self, pending: bool, limit: int = APPROVAL_LIST_LIMIT) -> list[Approval]:
        """Requests still waiting (newest first), or ones already decided or expired."""
        waiting = Approval.status == ApprovalStatus.PENDING
        statement = (
            select(Approval)
            .where(waiting if pending else ~waiting)
            .order_by(Approval.id.desc())
            .limit(limit)
        )
        async with self._session_factory() as session:
            approvals = list((await session.scalars(statement)).all())
        if not pending:
            return approvals
        # Old requests can no longer be approved; leave them out of the "waiting" list.
        oldest_allowed = self._clock.now() - APPROVAL_LIFETIME
        return [approval for approval in approvals if approval.created_at >= oldest_allowed]

    async def decide(self, approval_id: int, approved: bool) -> Approval:
        """Record the owner's decision; raises if it was already decided or has expired."""
        status = ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        oldest_allowed = self._clock.now() - APPROVAL_LIFETIME
        # One UPDATE that only matches a pending, fresh request: two taps at the same moment
        # cannot both succeed.
        statement = (
            update(Approval)
            .where(
                Approval.id == approval_id,
                Approval.status == ApprovalStatus.PENDING,
                Approval.created_at >= oldest_allowed,
            )
            .values(status=status, decided_at=self._clock.now())
            .returning(Approval)
        )
        async with self._session_factory() as session:
            decided = await session.scalar(statement)
            await session.commit()
        if decided is None:
            raise ApprovalNotPendingError(await self._why_not_pending(approval_id))
        return decided

    async def _why_not_pending(self, approval_id: int) -> str:
        """Explain why a request cannot be decided, expiring it if it is too old."""
        async with self._session_factory() as session:
            approval = await session.get(Approval, approval_id)
            if approval is None:
                return f"There is no approval request #{approval_id}."
            if approval.status == ApprovalStatus.PENDING:
                approval.status = ApprovalStatus.EXPIRED
                await session.commit()
                return "This request expired, so it was not run. Ask again if you still want it."
            return f"This request was already {approval.status.value}."
