"""The eval report: every attempt's result, a score table, and a JSON file to compare runs."""

import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from grove.core.config import Settings
from grove.models.config import TaskType, load_models_config
from tests.evals.checks import AttemptResult

RESULTS_FOLDER = Path(__file__).parent / "results"
TASK_COLUMN_WIDTH = 24
FILE_TIME_FORMAT = "%Y-%m-%d_%H%M%S"


def chat_model_name() -> str:
    """The chat model the evals ran with, e.g. "groq/openai/gpt-oss-120b"."""
    chat = load_models_config(Settings().models_config_path).tasks[TaskType.CHAT]
    return f"{chat.provider}/{chat.model}"


def average(numbers: list[int]) -> int:
    """The whole-number average, or 0 for an empty list."""
    return round(sum(numbers) / len(numbers)) if numbers else 0


class EvalReport:
    """Collects attempt results during the run and sums them up at the end."""

    def __init__(self) -> None:
        """Start with no results."""
        self.results: list[AttemptResult] = []

    def add(self, results: list[AttemptResult]) -> None:
        """Add one task's attempts."""
        self.results.extend(results)

    def by_task(self) -> dict[str, list[AttemptResult]]:
        """Attempts grouped by task, in the order the tasks ran."""
        grouped: dict[str, list[AttemptResult]] = defaultdict(list)
        for result in self.results:
            grouped[result.task_id].append(result)
        return grouped

    def overall_rate(self) -> float:
        """Share of all attempts that passed."""
        return sum(result.passed for result in self.results) / len(self.results)

    def lines(self) -> list[str]:
        """The score table: one line per task, then the overall score."""
        lines = []
        for task_id, results in self.by_task().items():
            passed = sum(result.passed for result in results)
            mark = "PASS" if passed == len(results) else "FLAKY" if passed else "FAIL"
            first_problem = next((r.problems[0] for r in results if r.problems), "")
            tokens = average([r.outcome.input_tokens for r in results if r.outcome])
            lines.append(
                f"{mark:5}  {task_id:{TASK_COLUMN_WIDTH}} {passed}/{len(results)}  "
                f"{tokens:>6,} tok  {first_problem}"
            )
        lines.append(f"Overall: {self.overall_rate():.0%} of {len(self.results)} attempts passed")
        lines.append(self.cost_line())
        return lines

    def cost_line(self) -> str:
        """Average input tokens, model calls and seconds per attempt."""
        outcomes = [result.outcome for result in self.results if result.outcome]
        tokens = average([outcome.input_tokens for outcome in outcomes])
        calls = sum(outcome.model_calls for outcome in outcomes) / max(len(outcomes), 1)
        seconds = sum(result.seconds for result in self.results) / len(self.results)
        return f"Per attempt: {tokens:,} input tokens, {calls:.1f} model calls, {seconds:.1f} s"

    def save(self) -> Path:
        """Write every attempt to a JSON file in tests/evals/results/ and return its path."""
        RESULTS_FOLDER.mkdir(exist_ok=True)
        finished = datetime.now(UTC)
        path = RESULTS_FOLDER / f"eval_{finished.strftime(FILE_TIME_FORMAT)}.json"
        data = {
            "finished_at": finished.isoformat(),
            "chat_model": chat_model_name(),
            "overall_pass_rate": round(self.overall_rate(), 3),
            "attempts": [result.model_dump() for result in self.results],
        }
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return path
