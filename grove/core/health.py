"""Is Grove healthy? Checks for the database, Redis, and the background worker.

The worker writes a heartbeat to Redis every minute. The key expires on its own, so if the
worker stops (crash, stuck, can't reach the database) the key disappears. The server's
/health endpoint reports it, and the WorkerWatchdog tells the owner on Telegram.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from enum import StrEnum

from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from grove.core.config import Clock
from grove.core.logging import get_logger

logger = get_logger(__name__)

HEARTBEAT_KEY = "grove:worker:heartbeat"
# The worker beats every minute; three missed beats in a row means it has stopped.
HEARTBEAT_LIFETIME = timedelta(minutes=3)
# A check that takes longer than this counts as down, so /health always answers quickly.
CHECK_TIMEOUT_SECONDS = 3
WATCHDOG_INTERVAL_SECONDS = 60
WORKER_DOWN_TEXT = (
    "⚠️ My background worker isn't running ({state}), so reminders, scheduled jobs and the "
    "morning brief won't go out. Start it again: `docker compose up -d worker` on the "
    "server, or `uv run grove-worker` on your PC."
)
WORKER_BACK_TEXT = "✅ My background worker is running again; reminders are back on."

# Sends the owner a message, e.g. TelegramNotifier.send.
Notify = Callable[[str], Awaitable[None]]


class CheckState(StrEnum):
    """How one part of Grove is doing."""

    OK = "ok"
    DOWN = "down"


class WorkerState(StrEnum):
    """Whether the background worker is alive, as far as its heartbeat shows."""

    RUNNING = "running"
    STOPPED = "stopped"
    # Redis is down, so the heartbeat cannot be read (the worker needs Redis too).
    UNKNOWN = "unknown"


class HealthReport(BaseModel):
    """The state of each part Grove needs."""

    database: CheckState
    redis: CheckState
    worker: WorkerState

    @property
    def healthy(self) -> bool:
        """The server can do its job: its database and Redis answer.

        The worker is reported but not counted: it is a separate process, and the server
        still answers messages without it. The watchdog alerts the owner about it instead.
        """
        return self.database == CheckState.OK and self.redis == CheckState.OK


def create_redis_client(host: str, port: int) -> Redis:
    """A Redis client that gives up quickly when Redis is down, so checks never hang."""
    return Redis(host=host, port=port, socket_connect_timeout=CHECK_TIMEOUT_SECONDS)


class WorkerHeartbeat:
    """Written by the worker every minute, read by the server."""

    def __init__(self, redis: Redis, clock: Clock) -> None:
        """Use the given Redis, and the clock to stamp each beat."""
        self._redis = redis
        self._clock = clock

    async def beat(self) -> None:
        """Say "the worker is alive"; the key expires by itself if no new beat comes."""
        await self._redis.set(HEARTBEAT_KEY, self._clock.now().isoformat(), ex=HEARTBEAT_LIFETIME)

    async def worker_state(self) -> WorkerState:
        """RUNNING if a recent beat is there, STOPPED if not, UNKNOWN if Redis is down."""
        try:
            last_beat = await asyncio.wait_for(
                self._redis.get(HEARTBEAT_KEY), CHECK_TIMEOUT_SECONDS
            )
        except (RedisError, OSError, TimeoutError):
            return WorkerState.UNKNOWN
        return WorkerState.RUNNING if last_beat is not None else WorkerState.STOPPED


class HealthChecker:
    """Checks the database, Redis, and the worker heartbeat, for /health."""

    def __init__(self, engine: AsyncEngine, redis: Redis, heartbeat: WorkerHeartbeat) -> None:
        """Check the given database and Redis."""
        self._engine = engine
        self._redis = redis
        self._heartbeat = heartbeat

    async def check(self) -> HealthReport:
        """Check every part and report each one."""
        database, redis, worker = await asyncio.gather(
            self._check_database(), self._check_redis(), self._heartbeat.worker_state()
        )
        return HealthReport(database=database, redis=redis, worker=worker)

    async def is_worker_running(self) -> bool:
        """False only when it is certain that the worker is off."""
        return await self._heartbeat.worker_state() != WorkerState.STOPPED

    async def _check_database(self) -> CheckState:
        """OK if Postgres answers a trivial query in time."""
        try:
            await asyncio.wait_for(self._run_trivial_query(), CHECK_TIMEOUT_SECONDS)
        except (SQLAlchemyError, OSError, TimeoutError) as error:
            logger.warning("health_database_down", error=repr(error))
            return CheckState.DOWN
        return CheckState.OK

    async def _run_trivial_query(self) -> None:
        """Run SELECT 1."""
        async with self._engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def _check_redis(self) -> CheckState:
        """OK if Redis answers a ping in time."""
        try:
            await asyncio.wait_for(self._redis.ping(), CHECK_TIMEOUT_SECONDS)
        except (RedisError, OSError, TimeoutError) as error:
            logger.warning("health_redis_down", error=repr(error))
            return CheckState.DOWN
        return CheckState.OK


class WorkerWatchdog:
    """Tells the owner once when the worker stops, and once when it is back."""

    def __init__(self, heartbeat: WorkerHeartbeat, notify: Notify) -> None:
        """Watch the given heartbeat and send alerts with `notify`."""
        self._heartbeat = heartbeat
        self._notify = notify
        self._alerted = False

    async def check_once(self) -> None:
        """Look at the heartbeat and send an alert if the worker's state changed."""
        state = await self._heartbeat.worker_state()
        if state != WorkerState.RUNNING and not self._alerted:
            logger.error("worker_not_running", state=state)
            await self._notify(WORKER_DOWN_TEXT.format(state=state))
            self._alerted = True
        elif state == WorkerState.RUNNING and self._alerted:
            logger.info("worker_running_again")
            await self._notify(WORKER_BACK_TEXT)
            self._alerted = False

    async def run_forever(self) -> None:
        """Check every minute until cancelled; the first check waits one interval.

        `notify` must handle its own sending errors, so one failed alert never stops the loop.
        """
        while True:
            # Waiting first gives a worker started at the same time a chance to beat.
            await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)
            await self.check_once()
