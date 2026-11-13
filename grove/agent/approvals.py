"""ApprovalStore: requests to run write tools, and the owner's decisions on them.

When the agent wants to change something (send, save, buy), its run pauses and a row is saved
here. The owner approves or rejects it (e.g. with Telegram buttons), and the run resumes. A
request can be decided only once, so a double tap or a retry can never run an action twice.
"""

from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.core.config import Clock
from grove.core.database import Approval, ApprovalStatus

# An old request may no longer make sense ("book the 5 pm slot" two days later).
APPROVAL_LIFETIME = timedelta(hours=24)


class ApprovalNotPendingError(Exception):
    """The request was already decided, has expired, or does not exist."""


class ApprovalStore:
    """Saves approval requests and records the owner's decision on each one exactly once."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        """Use the given database, and the clock to tell when a request has expired."""
        self._session_factory = session_factory
        self._clock = clock

    async def request(
        self,
        run_id: str,
        interrupt_id: str,
        conversation_id: int,
        tool_name: str,
        arguments: dict[str, object],
        summary: str,
    ) -> Approval:
        """Save a request, or return the existing one if this pause was already saved."""
        async with self._session_factory() as session:
            existing = await session.scalar(
                select(Approval).where(Approval.interrupt_id == interrupt_id)
            )
            if existing is not None:
                return existing
            approval = Approval(
                run_id=run_id,
                interrupt_id=interrupt_id,
                conversation_id=conversation_id,
                tool_name=tool_name,
                arguments=arguments,
                summary=summary,
            )
            session.add(approval)
            await session.commit()
            return approval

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
