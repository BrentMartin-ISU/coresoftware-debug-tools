"""The CI workflow runs what a contributor runs, and carries nothing that reaches a private machine."""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def test_ci_runs_lint_tests_scrub():
    text = WORKFLOW.read_text(encoding="utf-8")
    for step in (
        "ruff check",
        "ruff format --check",
        'pytest -q -m "not stack"',
        "csdebug scrub",
        "pip install --no-build-isolation --no-deps -e .",
        "--require-hashes",
    ):
        assert step in text, step
    assert re.search(r"^on:\s*\n\s+push:", text, re.M) and "pull_request:" in text


def test_ci_runs_install_twice_from_elsewhere():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  checks:") : text.index("\n  cases:")]
    command = 'python "$GITHUB_WORKSPACE/install.py"'
    assert job.count(command) >= 2
    assert job.index("cd /") < job.index(command)


def test_ci_reaches_no_private_machine():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "cvmfs" not in text.lower()
    assert not re.search(r"://[^\s/:]+:\d{2,5}", text)


def test_ci_cases_job_is_informational():
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text[text.index("\n  cases:") :]
    assert "continue-on-error: true" in job
    assert 'STACK = "none"' in job and "csdebug cases" in job
    assert "clang-tidy-20" in job and "g++-14" in job
