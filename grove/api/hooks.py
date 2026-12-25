"""Webhooks: other programs tell Grove that something happened (`POST /hooks/<token>`).

Each webhook trigger has its own secret address. There is no login: whoever knows the address can
send events, and nothing else. An event is only saved here; the worker judges it as data, like an
email, so a stranger's event can't make Grove change anything without the owner's approval.
"""

import logging
import re

from arq.connections import ArqRedis
from fastapi import APIRouter, HTTPException, Request, status
from redis.asyncio import Redis
from redis.exceptions import RedisError

from grove.core.logging import get_logger
from grove.memory.schedules import HookFullError, HookNotFoundError, ScheduleService

logger = get_logger(__name__)

HOOK_PATH = "/hooks/"
MAX_BODY_BYTES = 256 * 1024
WATCH_NOW_JOB = "watch-triggers-now"
UNKNOWN_HOOK = "There is no webhook here."
BODY_TOO_BIG = "The event is too big."
TOO_MANY_EVENTS = "Too many events are waiting. Try again in a minute."
RETRY_AFTER_SECONDS = 60
TOKEN_IN_PATH = re.compile(r"(/hooks/)[^\s?\"]+")

hooks_router = APIRouter()


class EventInbox:
    """Takes events in and wakes the worker."""

    def __init__(self, schedules: ScheduleService, redis: Redis) -> None:
        """Save events with the schedule service; wake the worker through Redis."""
        self._schedules = schedules
        self._queue = ArqRedis(connection_pool=redis.connection_pool)

    async def receive(self, token: str, body: str) -> None:
        """Save one event and ask the worker to look now."""
        await self._schedules.receive_event(token, body)
        try:
            # The same job ID, so a burst of events asks only once.
            await self._queue.enqueue_job(WATCH_NOW_JOB, _job_id=WATCH_NOW_JOB)
        except (RedisError, OSError) as error:
            # Nothing is lost: the worker looks every minute anyway.
            logger.warning("worker_not_woken", error=repr(error))


async def read_body(request: Request) -> str:
    """The request's body as text, refusing one that is too big before reading all of it."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, BODY_TOO_BIG)
    return body.decode("utf-8", errors="replace")


@hooks_router.post(HOOK_PATH + "{token}", status_code=status.HTTP_202_ACCEPTED)
async def receive_event(token: str, request: Request) -> dict[str, str]:
    """Take in an event for the webhook trigger with this address."""
    body = await read_body(request)
    try:
        await request.app.state.event_inbox.receive(token, body)
    except HookNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_HOOK) from error
    except HookFullError as error:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            TOO_MANY_EVENTS,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from error
    return {"status": "received"}


class HideHookTokens(logging.Filter):
    """Keeps webhook addresses out of the server's request log."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Replace the secret part of a logged path; every record is kept."""
        if isinstance(record.args, tuple):
            record.args = tuple(
                TOKEN_IN_PATH.sub(r"\1...", item) if isinstance(item, str) else item
                for item in record.args
            )
        return True
