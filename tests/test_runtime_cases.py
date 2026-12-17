"""csdebug/runtime/cases.py: the judging of runtime case results, the driver files and their expectations, the log
reading and the bounded run (no build here: the drivers are built and run by the stack test)."""

import os
import time
import tomllib
from pathlib import Path

import pytest

from csdebug import settings
from csdebug.cases import CASES
from csdebug.runtime import cases, report

NULL_MESSAGE = "member access within null pointer of type 'const struct Track'"
ASSERT_MESSAGE = "libstdc++ assertion '__n < this->size()' failed"
NULL = {"flagged": "null"}
BLIND = {"flagged": False, "reason": "UBSan's bounds skips it"}


def rep(message: str) -> report.Report:
    return report.Report("a.cc", 1, 1, message, ())


def test_flagged_case_ok():
    [(case, ok, line)] = cases.judge({"a": NULL}, {"a": [rep(NULL_MESSAGE)]})
    assert (case, ok) == ("a", True) and line.startswith("ok    a:")


def test_flagged_case_without_reports_fails():
    [(_, ok, line)] = cases.judge({"a": NULL}, {"a": []})
    assert not ok and line.startswith("FAIL  a:") and "nothing" in line


def test_flagged_case_with_another_kind_fails():
    [(_, ok, line)] = cases.judge({"a": NULL}, {"a": [rep(ASSERT_MESSAGE)]})
    assert not ok and "libstdc++ assertion" in line


def test_flagged_kinds():
    assert cases.judge({"a": {"flagged": "assert"}}, {"a": [rep(ASSERT_MESSAGE)]})[0][1]
    assert cases.judge({"a": {"flagged": "bounds"}}, {"a": [rep("index 11 out of bounds for type 'float [10]'")]})[0][1]


def test_blind_case_with_report_fails():
    [(_, ok, line)] = cases.judge({"a": BLIND}, {"a": [rep("index 11 out of bounds for type 'float [10]'")]})
    assert not ok and line.startswith("FAIL  a:") and "out of bounds" in line


def test_blind_case_silent_ok():
    [(_, ok, line)] = cases.judge({"a": BLIND}, {"a": []})
    assert ok and "skips" in line


def test_blind_case_without_driver_says_not_run():
    [(_, ok, line)] = cases.judge({"a": BLIND}, {})
    assert ok and "not run" in line


def test_flagged_case_without_driver_fails():
    [(_, ok, line)] = cases.judge({"a": NULL}, {})
    assert not ok and "no driver" in line


def test_driver_that_could_not_run_fails():
    [(_, ok, line)] = cases.judge({"a": NULL}, {"a": "did not compile (exit 1)"})
    assert not ok and "did not compile (exit 1)" in line
    assert not cases.judge({"a": BLIND}, {"a": "ran past 60 s"})[0][1]


def test_blind_needs_reason():
    with pytest.raises(ValueError, match="a"):
        cases.judge({"a": {"flagged": False}}, {})


def test_bad_entries_rejected():
    with pytest.raises(ValueError, match="flagged"):
        cases.judge({"a": {"flagged": "overflow"}}, {})
    with pytest.raises(ValueError, match="flagged"):
        cases.judge({"flagged": False}, {})


def test_every_case_has_an_entry():
    assert sorted(p.stem for p in CASES.glob("*.cc")) == sorted(cases.load_expected())


def test_drivers_match_expectations():
    expected = cases.load_expected()
    drivers = {p.stem for p in cases.DRIVERS.glob("*.cc")}
    needed = {case for case, entry in expected.items() if entry["flagged"]} | {"overflow_after_guard"}
    assert needed <= drivers
    assert drivers <= set(expected)


def test_flagged_kinds_are_known():
    assert {e["flagged"] for e in cases.load_expected().values()} <= {False, *cases.KINDS}


def test_drivers_are_installed():
    pyproject = tomllib.loads((settings.ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    data = pyproject["tool"]["setuptools"]["package-data"]["csdebug"]
    assert "cases/runtime/*.cc" in data and "cases/runtime/*.toml" in data


def test_read_reports_from_both_logs(tmp_path):
    (tmp_path / "ubsan.101").write_text(f"a.cc:3:5: runtime error: {NULL_MESSAGE}\n", encoding="utf-8")
    (tmp_path / "ubsan.assert").write_text(f"/x/array:208:1: runtime error: {ASSERT_MESSAGE}\n", encoding="utf-8")
    output = f"noise\nb.cc:1:1: runtime error: {ASSERT_MESSAGE}\nc.cc:1:1: runtime error: {NULL_MESSAGE}\n"
    messages = [r.message for r in cases.read_reports(tmp_path, output)]
    # the program's output counts only for assertions (the handler's fallback); both log files are read
    assert sorted(messages) == sorted([NULL_MESSAGE, ASSERT_MESSAGE, ASSERT_MESSAGE])


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def test_bounded_stops_the_whole_process_group(tmp_path):
    env = {"PATH": os.environ["PATH"]}
    start = time.monotonic()
    code = cases.bounded(["sh", "-c", "sleep 30 & echo $! > pid; wait"], tmp_path, env, tmp_path / "log", 1)
    assert code is None and time.monotonic() - start < 10
    pid = int((tmp_path / "pid").read_text())
    for _ in range(20):  # the kill is sent; give the system a moment to reap
        if not _alive(pid):
            break
        time.sleep(0.1)
    assert not _alive(pid)


def test_bounded_returns_the_exit_code_and_writes_the_log(tmp_path):
    env = {"PATH": os.environ["PATH"]}
    assert cases.bounded(["sh", "-c", "echo hi; exit 3"], tmp_path, env, tmp_path / "log", 30) == 3
    assert (tmp_path / "log").read_text() == "hi\n"
