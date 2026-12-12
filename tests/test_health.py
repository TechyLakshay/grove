"""Tests for the health checks: database, Redis, worker heartbeat, and the watchdog alerts."""

from sqlalchemy.ext.asyncio import create_async_engine

from grove.core.health import (
    HEARTBEAT_KEY,
    HEARTBEAT_LIFETIME,
    WORKER_BACK_TEXT,
    CheckState,
    HealthChecker,
    WorkerHeartbeat,
    WorkerState,
    WorkerWatchdog,
)
from tests.fakes import TEST_CLOCK, TEST_NOW, FakeRedis

# Nothing listens on port 1, so connecting fails at once.
UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://grove:wrong@127.0.0.1:1/grove"


async def test_heartbeat_shows_whether_the_worker_is_running() -> None:
    """A fresh beat means running; once the key expires, stopped; Redis down, unknown."""
    redis = FakeRedis()
    heartbeat = WorkerHeartbeat(redis, TEST_CLOCK)

    before_any_beat = await heartbeat.worker_state()
    await heartbeat.beat()
    after_beat = await heartbeat.worker_state()
    redis.expire(HEARTBEAT_KEY)
    after_expiry = await heartbeat.worker_state()
    redis.down = True

    assert before_any_beat == WorkerState.STOPPED
    assert after_beat == WorkerState.RUNNING
    assert redis.lifetimes[HEARTBEAT_KEY] == HEARTBEAT_LIFETIME
    assert after_expiry == WorkerState.STOPPED
    assert await heartbeat.worker_state() == WorkerState.UNKNOWN


async def test_healthy_when_database_and_redis_answer(test_database_url: str) -> None:
    """Both answer: healthy, even before the worker has beaten (it is reported, not counted)."""
    engine = create_async_engine(test_database_url)
    redis = FakeRedis()
    try:
        report = await HealthChecker(engine, redis, WorkerHeartbeat(redis, TEST_CLOCK)).check()
    finally:
        await engine.dispose()

    assert (report.database, report.redis, report.worker) == (
        CheckState.OK,
        CheckState.OK,
        WorkerState.STOPPED,
    )
    assert report.healthy


async def test_unhealthy_when_the_database_or_redis_is_down() -> None:
    """A database that can't be reached and Redis down are both reported as down."""
    engine = create_async_engine(UNREACHABLE_DATABASE_URL)
    redis = FakeRedis(down=True)
    try:
        report = await HealthChecker(engine, redis, WorkerHeartbeat(redis, TEST_CLOCK)).check()
    finally:
        await engine.dispose()

    assert (report.database, report.redis, report.worker) == (
        CheckState.DOWN,
        CheckState.DOWN,
        WorkerState.UNKNOWN,
    )
    assert not report.healthy


async def test_watchdog_alerts_once_when_the_worker_stops_and_once_when_back() -> None:
    """No repeated alerts every minute: one when it stops, one when it is running again."""
    redis = FakeRedis()
    heartbeat = WorkerHeartbeat(redis, TEST_CLOCK)
    sent: list[str] = []

    async def record(text: str) -> None:
        """Record the alert instead of sending it."""
        sent.append(text)

    watchdog = WorkerWatchdog(heartbeat, record)
    await heartbeat.beat()
    await watchdog.check_once()
    redis.expire(HEARTBEAT_KEY)
    await watchdog.check_once()
    await watchdog.check_once()
    await heartbeat.beat()
    await watchdog.check_once()

    assert len(sent) == 2
    assert "worker isn't running (stopped)" in sent[0]
    assert sent[1] == WORKER_BACK_TEXT
    assert redis.values[HEARTBEAT_KEY] == TEST_NOW.isoformat()
