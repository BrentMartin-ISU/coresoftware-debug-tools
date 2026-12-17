"""csdebug runtime --cases: the rebuilt bug cases run under the ubsan pass's checks, each against its expectation.

Each csdebug/cases/runtime/<case>.cc is a driver: it includes the case (../<case>.cc) and has a main that hits the bug.
It is built with the stack's g++ and the pass's flags, linked with the assertion handler, and run with UBSan and the
assertion log going to its own folder in out/<clone>/runtime/cases/. csdebug/cases/runtime/expected.toml says per case
what the checks must report: flagged = "null" | "bounds" | "assert" (a report whose message has "null pointer",
"out of bounds" or "libstdc++ assertion"), or flagged = false with the reason (a blind spot; it fails if it starts
reporting). A blind case without a driver is not run. A recoverable null report is followed by the real null read, so
a driver may die of SIGSEGV: only the logged reports count, never the exit code.
Prints "ok"/"FAIL" per case and "runtime cases: N ok, M failed". Exit 0: all as expected; 1: some not; 2: could not run.
"""

import os
import shutil
import signal
import subprocess
import sys
import tomllib
from collections.abc import Mapping
from pathlib import Path

from csdebug import settings, stack
from csdebug.runtime import build, report, run

DRIVERS = Path(__file__).resolve().parents[1] / "cases" / "runtime"
KINDS = {"null": "null pointer", "bounds": "out of bounds", "assert": report.ASSERTION}
COMPILE_TIMEOUT = 300  # seconds
RUN_TIMEOUT = 60


def load_expected(path: Path = DRIVERS / "expected.toml") -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _verdict(case: str, entry: dict, got: list[report.Report] | str | None) -> tuple[bool, str]:
    flagged, reason = entry["flagged"], entry.get("reason")
    if isinstance(got, str):
        return False, f"FAIL  {case}: the driver did not run: {got}"
    if got is None:
        if flagged:
            return False, f"FAIL  {case}: expected {flagged} but there is no driver"
        return True, f"ok    {case}: blind spot, not run ({reason})"
    if flagged is False:
        if got:
            return False, f"FAIL  {case}: expected nothing (blind spot), got: {got[0].message}"
        return True, f"ok    {case}: blind spot, silent ({reason})"
    hits = [r for r in got if KINDS[flagged] in r.message]
    if hits:
        return True, f"ok    {case}: flagged by {flagged} ({hits[0].message})"
    return False, f"FAIL  {case}: expected {flagged}, got {got[0].message if got else 'nothing'}"


def judge(expected: dict, reports_by_case: dict[str, list[report.Report] | str]) -> list[tuple[str, bool, str]]:
    """(case, ok, line to print) per expectation; a str value is why its driver could not run, a case that is not in
    reports_by_case has no driver."""
    results = []
    for case, entry in sorted(expected.items()):
        if not isinstance(entry, dict):
            raise ValueError(f"expected.toml: {case} = {entry!r} is not a case table ([{case}] with flagged = ...)")
        flagged = entry.get("flagged")
        if flagged is False and not entry.get("reason"):
            raise ValueError(f"expected.toml: {case} is a blind spot without a reason")
        if flagged is not False and flagged not in KINDS:
            raise ValueError(f"expected.toml: {case} needs flagged = {' | '.join(KINDS)} or flagged = false")
        results.append((case, *_verdict(case, entry, reports_by_case.get(case))))
    return results


def read_reports(folder: Path, output: str) -> list[report.Report]:
    """A run's reports: the assertions its handler wrote to the program's output when its log failed, then every
    ubsan.* log (UBSan's, and the assertion log, which is named to match)."""
    reports = run.fallback_reports(output)
    for path in sorted(folder.glob("ubsan.*")):
        reports.extend(report.parse_ubsan(path.read_text(encoding="utf-8", errors="replace")))
    return reports


def bounded(command: list[str], cwd: Path, env: Mapping[str, str], log: Path, timeout: int) -> int | None:
    """Run in its own session with the output in `log`; the exit code, or None when it ran past `timeout` (the whole
    process group is killed)."""
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen(
            command, cwd=cwd, env=dict(env), stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            return None
        except BaseException:  # Ctrl-C reaches only us: stop the child too
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            raise


def run_driver(driver: Path, work: Path, env: Mapping[str, str]) -> list[report.Report] | str:
    """Build and run one driver in `work`: its reports, or why it could not run."""
    work.mkdir()
    lib = work.parent / "install" / "lib"
    flags = [*env["CXXFLAGS"].split(), *env["LDFLAGS"].split()]
    compile_ = ["g++", *flags, "-o", "driver", str(driver), *env["LIBS"].split(), f"-Wl,-rpath,{lib}"]
    code = bounded(compile_, work, env, work / "compile.log", COMPILE_TIMEOUT)
    if code is None:
        return f"the compile ran past {COMPILE_TIMEOUT} s and was stopped"
    if code != 0:
        return f"did not compile (exit {code}; log: {work / 'compile.log'})"
    options = f"print_stacktrace=1:halt_on_error=0:log_path={work}/ubsan"
    run_env = {**env, "UBSAN_OPTIONS": options, "CSDEBUG_ASSERT_LOG": str(work / build.ASSERT_LOG)}
    code = bounded([str(work / "driver")], work, run_env, work / "out.log", RUN_TIMEOUT)
    if code is None:
        return f"it ran past {RUN_TIMEOUT} s and was stopped"
    return read_reports(work, (work / "out.log").read_text(encoding="utf-8", errors="replace"))


def run_cases() -> int:
    try:
        expected = load_expected()
        env = stack.stack_env(stack.release())
        folder = build.pass_dir(settings.ROOT).parent / "cases"
        with run.checkout_lock(folder.parent):  # beside the chain run's folder, so the two don't share a lock
            shutil.rmtree(folder, ignore_errors=True)
            build_env = build.build_env(env, folder / "install")
            print(f"runtime cases: building the assertion handler and the drivers in {folder}", flush=True)
            build.build_assert_handler(folder, build_env)
            drivers = {p.stem: p for p in sorted(DRIVERS.glob("*.cc"))}
            by_case = {case: run_driver(path, folder / case, build_env) for case, path in drivers.items()}
        results = judge(expected, by_case)
    except (RuntimeError, ValueError, OSError, build.BuildError, tomllib.TOMLDecodeError) as e:
        print(f"runtime cases: {e}", file=sys.stderr)
        return 2
    lines = [line for _, _, line in results]
    unmatched = sorted(set(by_case) - set(expected))
    lines += [f"FAIL  {name}: a driver without an expectation" for name in unmatched]
    for line in lines:
        print(line)
    bad = sum(not ok for _, ok, _ in results) + len(unmatched)
    print(f"runtime cases: {len(lines) - bad} ok, {bad} failed")
    return 1 if bad else 0
