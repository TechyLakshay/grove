"""Fixtures for the evals: how many attempts per task, and the report printed at the end."""

import pytest

from tests.evals.report import EvalReport

REPORT_KEY = pytest.StashKey[EvalReport]()


@pytest.fixture
def eval_attempts(request: pytest.FixtureRequest) -> int:
    """Attempts per task, from --eval-attempts."""
    return int(request.config.getoption("--eval-attempts"))


@pytest.fixture
def eval_report(request: pytest.FixtureRequest) -> EvalReport:
    """The report shared by every task in this run."""
    stash = request.config.stash
    if REPORT_KEY not in stash:
        stash[REPORT_KEY] = EvalReport()
    return stash[REPORT_KEY]


def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter, config: pytest.Config
) -> None:
    """After an eval run: print the score table and save every attempt to a JSON file."""
    report = config.stash.get(REPORT_KEY, None)
    if report is None or not report.results:
        return
    terminalreporter.section("Grove eval scores")
    for line in report.lines():
        terminalreporter.write_line(line)
    terminalreporter.write_line(f"Details: {report.save()}")
