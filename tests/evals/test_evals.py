"""Grove's evals: each task in tasks.yaml, tried a few times with the real model.

Not part of the normal test run (they cost tokens). Run them with:
    uv run pytest -m eval                        every task, 3 attempts each
    uv run pytest -m eval --eval-attempts 1      one attempt each (quicker, cheaper)
    uv run pytest -m eval -k calendar            only tasks whose ID contains "calendar"
A task passes when enough of its attempts pass (min_pass_rate, default 2 of 3). The scores
are printed at the end and saved to tests/evals/results/.
"""

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.evals.checks import EvalTask, load_tasks
from tests.evals.harness import DailyLimitError, open_eval_grove
from tests.evals.report import EvalReport

pytestmark = pytest.mark.eval

TASKS = load_tasks()


@pytest.mark.parametrize("task", TASKS, ids=[task.id for task in TASKS])
async def test_task(
    task: EvalTask,
    database_session_factory: async_sessionmaker[AsyncSession],
    tmp_path: Path,
    eval_attempts: int,
    eval_report: EvalReport,
) -> None:
    """Grove does what the task expects in enough of its attempts."""
    try:
        async with open_eval_grove(database_session_factory, tmp_path) as grove:
            results = [
                await grove.attempt(task, attempt) for attempt in range(1, eval_attempts + 1)
            ]
    except DailyLimitError as error:
        # Every later task would fail the same way, so the whole run stops here.
        pytest.exit(str(error), returncode=1)
    eval_report.add(results)

    passed = sum(result.passed for result in results)
    failures = "\n".join(
        f"  attempt {result.attempt}: {'; '.join(result.problems)}"
        for result in results
        if not result.passed
    )
    assert passed / len(results) >= task.min_pass_rate, (
        f"{task.id}: {passed}/{len(results)} attempts passed\n{failures}"
    )
