"""Rebuilt bug cases: what the analyzer sweep can and cannot see.

    csdebug cases      (from any folder)

Each csdebug/cases/*.cc holds one bug, using the standard library only; csdebug/cases/expected.toml says per case whether
the sweep's checks (sweep.CHECKS) flag it, and with which check, or that it is a known blind spot (flagged = false,
with the reason). It runs the analyzer on the cases through clang_tidy.analyze and prints one line per case:
  ok    <case>: flagged by <check>            ok    <case>: blind spot (<reason>)
  FAIL  <case>: expected ..., got ...
then "cases: N ok, M failed". A case that differs from its expectation fails in either direction, so a blind spot
that starts being flagged (a new LLVM) shows up. Exit 0 when every case is as expected, 1 when not, 2 when the
analyzer could not run.
"""

import argparse
import json
import sys
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from csdebug import compile_commands, stack
from csdebug.clang_tidy import Diagnostic, analyze
from csdebug.sweep import CHECKS, _write

CASES = Path(__file__).resolve().parent / "cases"


def build_folder() -> Path:
    """compile_commands.json for the cases, one per clone of this tool (two clones must not share it)."""
    return compile_commands.out_dir(CASES.parent.parent) / "cases"


def result_path() -> Path:
    """The last run's outcome, read by the sweep's done-check (cases must pass on the sweep's stack)."""
    return build_folder() / "result.json"


def read_result() -> dict | None:
    """The last cases run, None when there is none; RuntimeError when it can't be read."""
    path = result_path()
    if not path.exists():
        return None
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        _ = result["ok"], result["release"], result["failed"]  # the fields the done-check reads: a KeyError here
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"cases result unreadable ({path}): {e}") from None
    return result


class Result(NamedTuple):
    case: str
    expected: str | None  # the check that must flag it; None = a blind spot, nothing may flag it
    got: tuple[str, ...]  # the analyzer checks that hit the case's file
    failed: bool  # the case did not compile, so it says nothing


def load_expected(path: Path = CASES / "expected.toml") -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def judge(expected: dict, diagnostics: list[Diagnostic]) -> list[Result]:
    results = []
    for case, entry in sorted(expected.items()):
        if not isinstance(entry, dict):
            raise ValueError(f"expected.toml: {case} = {entry!r} is not a case table ([{case}] with flagged = ...)")
        flagged = entry.get("flagged")
        if flagged is False and not entry.get("reason"):
            raise ValueError(f"expected.toml: {case} is a blind spot without a reason")
        if not (flagged is False or isinstance(flagged, str)):
            raise ValueError(f'expected.toml: {case} needs flagged = "<check>" or flagged = false')
        mine = [d for d in diagnostics if d.path == f"{case}.cc"]
        got = sorted({c for d in mine if d.level == "warning" for c in d.checks if c.startswith("clang-analyzer-")})
        results.append(Result(case, flagged or None, tuple(got), any(d.level == "error" for d in mine)))
    return results


def ok(r: Result) -> bool:
    if r.failed:
        return False
    return r.got == () if r.expected is None else r.expected in r.got


def run() -> int:
    expected = load_expected()
    files = sorted(p.name for p in CASES.glob("*.cc"))
    unmatched = sorted({f.removesuffix(".cc") for f in files} ^ set(expected))
    release = stack.release()  # once: the stack's ana link can move during a run
    env = stack.stack_env(release)
    diagnostics, _, _ = analyze(CASES, files, CHECKS, ".*", folder=build_folder(), env=env)
    results = judge(expected, diagnostics)
    for r in results:
        if ok(r):
            what = f"flagged by {r.expected}" if r.expected else f"blind spot ({expected[r.case]['reason']})"
            print(f"ok    {r.case}: {what}")
        else:
            got = "a compile error" if r.failed else (", ".join(r.got) or "nothing")
            print(f"FAIL  {r.case}: expected {r.expected or 'nothing (blind spot)'}, got {got}")
    for name in unmatched:
        print(f"FAIL  {name}: a case file without an expectation, or an expectation without a file")
    bad = sum(not ok(r) for r in results) + len(unmatched)
    result = {
        "version": 1,
        "release": release,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "ok": not bad,
        "failed": sorted([r.case for r in results if not ok(r)] + unmatched),
    }
    _write(result_path(), result)
    print(f"cases: {len(results) - sum(not ok(r) for r in results)} ok, {bad} failed")
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(
        prog="csdebug cases", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args(argv)
    try:
        return run()
    except (RuntimeError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"cases: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
