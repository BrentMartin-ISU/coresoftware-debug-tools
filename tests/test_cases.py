"""csdebug/cases.py: rebuilt bug cases judged against their expectations (flagged by a check, or a known blind spot)."""

import json

import pytest

from csdebug import cases
from csdebug.cases import CASES, Result, judge, load_expected, ok
from csdebug.clang_tidy import Diagnostic

NULL = "clang-analyzer-core.NullDereference"
BLIND = {"flagged": False, "reason": "no array-bounds check"}


def d(file: str, check: str = NULL, level: str = "warning") -> Diagnostic:
    return Diagnostic(file, 1, 1, level, "m", (check,) if level == "warning" else ())


def test_flagged_case_ok():
    [r] = judge({"a": {"flagged": NULL}}, [d("a.cc")])
    assert r == Result("a", NULL, (NULL,), False) and ok(r)


def test_blind_spot_ok():
    [r] = judge({"a": BLIND}, [])
    assert r == Result("a", None, (), False) and ok(r)


def test_blind_spot_that_fires_fails():
    [r] = judge({"a": BLIND}, [d("a.cc")])
    assert not ok(r)


def test_wrong_check_fails():
    [r] = judge({"a": {"flagged": NULL}}, [d("a.cc", "clang-analyzer-cplusplus.NewDelete")])
    assert not ok(r)


def test_hits_in_other_files_not_counted():
    [r] = judge({"a": BLIND}, [d("b.cc")])
    assert ok(r)


def test_compile_error_is_not_a_blind_spot():
    [r] = judge({"a": BLIND}, [d("a.cc", level="error")])
    assert r.failed and not ok(r)


def test_expected_entry_without_reason_rejected():
    with pytest.raises(ValueError, match="a"):
        judge({"a": {"flagged": False}}, [])


def test_every_case_file_has_an_expectation():
    assert sorted(p.stem for p in CASES.glob("*.cc")) == sorted(load_expected())


def test_cases_folder_is_per_checkout():
    from csdebug.cases import build_folder
    from csdebug.compile_commands import out_dir

    assert build_folder() == out_dir(CASES.parent.parent) / "cases"  # this tool's folder, one per clone of it


def test_non_table_entry_rejected():
    with pytest.raises(ValueError, match="flagged"):
        judge({"flagged": False}, [])


def test_run_writes_result(tmp_path, monkeypatch):
    expected = cases.load_expected()
    flagged = sorted(c for c, e in expected.items() if e["flagged"])
    hits = [d(f"{c}.cc", expected[c]["flagged"]) for c in flagged[1:]]  # the first flagged case is missed
    monkeypatch.setattr(cases, "analyze", lambda *a, **k: (hits, {}, {}))
    monkeypatch.setattr(cases, "build_folder", lambda: tmp_path)
    monkeypatch.setattr(cases.stack, "release", lambda: "ana.590")
    monkeypatch.setattr(cases.stack, "stack_env", lambda release: {})
    assert cases.run() == 1
    result = json.loads(cases.result_path().read_text(encoding="utf-8"))
    assert result["ok"] is False and result["failed"] == [flagged[0]] and result["release"] == "ana.590"
    assert result["version"] == 1 and result["finished"]


def test_release_looked_up_once(tmp_path, monkeypatch):
    links = iter(["ana.1", "ana.2"])  # the stack's ana link moving during the run
    seen: list = []
    monkeypatch.setattr(cases, "analyze", lambda *a, **k: seen.append(k["env"]) or ([], {}, {}))
    monkeypatch.setattr(cases, "build_folder", lambda: tmp_path)
    monkeypatch.setattr(cases.stack, "release", lambda: next(links))
    monkeypatch.setattr(cases.stack, "stack_env", lambda release: {"release": release})
    cases.run()
    assert seen == [{"release": "ana.1"}]
    assert json.loads(cases.result_path().read_text(encoding="utf-8"))["release"] == "ana.1"
