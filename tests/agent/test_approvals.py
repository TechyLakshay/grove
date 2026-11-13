"""Tests for ApprovalStore: requests are saved once and decided exactly once."""

from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from grove.agent.approvals import APPROVAL_LIFETIME, ApprovalNotPendingError, ApprovalStore
from grove.core.config import Clock
from grove.core.database import Approval, ApprovalStatus, Channel
from grove.memory.conversations import ConversationStore
from tests.fakes import TEST_CLOCK, TEST_NOW, TEST_TIMEZONE


@pytest.fixture
async def conversation_id(database_session_factory: async_sessionmaker[AsyncSession]) -> int:
    """A conversation the approval requests belong to."""
    store = ConversationStore(database_session_factory)
    owner = await store.get_or_create_owner()
    conversation = await store.start_conversation(owner.id, Channel.TELEGRAM)
    return conversation.id


async def make_request(store: ApprovalStore, conversation_id: int) -> Approval:
    """Save one request to send an email."""
    return await store.request(
        "chat-1", "pause-1:call-1", conversation_id, "send_email", {"to": "a@b.c"}, "Email a@b.c"
    )


async def test_the_same_pause_is_saved_once(
    database_session_factory: async_sessionmaker[AsyncSession], conversation_id: int
) -> None:
    """Asking again for the same pause returns the first request instead of a second one."""
    store = ApprovalStore(database_session_factory, TEST_CLOCK)

    first = await make_request(store, conversation_id)
    second = await make_request(store, conversation_id)

    assert second.id == first.id
    assert first.status == ApprovalStatus.PENDING


@pytest.mark.parametrize(("approved", "status"), [(True, "approved"), (False, "rejected")])
async def test_a_request_is_decided_only_once(
    database_session_factory: async_sessionmaker[AsyncSession],
    conversation_id: int,
    approved: bool,
    status: str,
) -> None:
    """The first decision counts; a second tap is refused, so nothing can run twice."""
    store = ApprovalStore(database_session_factory, TEST_CLOCK)
    request = await make_request(store, conversation_id)

    decided = await store.decide(request.id, approved)

    assert decided.status == status
    assert decided.decided_at is not None
    with pytest.raises(ApprovalNotPendingError, match=f"already {status}"):
        await store.decide(request.id, approved)


async def test_old_requests_expire_instead_of_running(
    database_session_factory: async_sessionmaker[AsyncSession], conversation_id: int
) -> None:
    """A request older than its lifetime cannot be approved; it is marked expired."""
    request = await make_request(
        ApprovalStore(database_session_factory, TEST_CLOCK), conversation_id
    )
    # The row's created_at is the real time; a clock far in the future makes it old.
    later = Clock(TEST_TIMEZONE, fixed_now=TEST_NOW + timedelta(days=3650) + APPROVAL_LIFETIME)
    store_later = ApprovalStore(database_session_factory, later)

    with pytest.raises(ApprovalNotPendingError, match="expired"):
        await store_later.decide(request.id, approved=True)
    with pytest.raises(ApprovalNotPendingError, match="already expired"):
        await store_later.decide(request.id, approved=True)


async def test_unknown_requests_are_explained(
    database_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A made-up request number gets a plain answer."""
    store = ApprovalStore(database_session_factory, TEST_CLOCK)

    with pytest.raises(ApprovalNotPendingError, match="no approval request #999"):
        await store.decide(999, approved=True)
