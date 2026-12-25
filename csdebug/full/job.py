"""One unedited macro, run from a snapshot under time and memory limits, and the result.json it leaves (a condor job).

Once the spec is read the result is never lost: any later trouble is a result with status "failed" and the reason.
The macro works in a scratch folder of its own; only result.json and the logs, capped, go to the spec's out/.
"""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

from csdebug import stack
from csdebug.finding import to_json
from csdebug.full.frames import named
from csdebug.full.watch import Watched, read_watch
from csdebug.runtime import build, layout, report, run

LOG_CAP = 64 << 20  # bytes of each log kept in out/
WATCH_FILE = "watch.txt"
ROOT_LOG = "root.log"


@dataclass(frozen=True)
class JobSpec:  # jobs/<name>.json, one key per field
    name: str  # the macro's path with "/" as "__", no ".C"
    macro: str  # absolute path in the macros copy
    macros: str  # that copy's root
    arguments: str  # C++ text between the parentheses
    events: int  # asked for; 0: the macro fixes its own count
    lists: dict[str, list[str]]  # file name in the job's folder -> its lines
    snapshot: str  # holds install/ and build.json
    source: str  # the run's frozen copy, read for packages, headers and classes
    prefix: str  # the path the libraries were compiled from (F/cache/source)
    out: str  # results/<name>/
    seconds: int
    memory_mib: int


@dataclass(frozen=True)
class Ended:
    code: int | None  # None when we stopped it
    stopped: str  # "", "time" or "memory"
    peak_mib: int


def _session(leader: int) -> Iterator[tuple[int, int]]:
    """(pid, resident pages) of every process in the session `leader` started."""
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_bytes().rsplit(b")", 1)[1].split()  # the name before ")" may hold anything
        except OSError:  # it ended meanwhile
            continue
        if int(fields[3]) == leader:
            yield int(stat.parent.name), int(fields[21])


def guarded(command: list[str], cwd: Path, env: Mapping[str, str], log: Path, seconds: int, memory_mib: int) -> Ended:
    """Run in its own session with the output in `log`, adding up the session's memory once a second; past a limit, or
    once the command has ended, everything left in the session is killed."""
    page = os.sysconf("SC_PAGE_SIZE")
    peak = 0
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen(
            command, cwd=cwd, env=dict(env), stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
        deadline = time.monotonic() + seconds
        try:
            while True:
                try:
                    code = p.wait(timeout=max(0, min(1, deadline - time.monotonic())))
                    return Ended(code, "", peak)
                except subprocess.TimeoutExpired:
                    pass
                used = sum(pages for _, pages in _session(p.pid)) * page >> 20
                peak = max(peak, used)
                if used > memory_mib:
                    return Ended(None, "memory", peak)
                if time.monotonic() >= deadline:
                    return Ended(None, "time", peak)
        finally:
            for pid, _ in _session(p.pid):  # not only the process group: a child may have made its own
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            p.wait()


def macro_status(canary: bool, ended: Ended, watched: Watched, asked: int) -> tuple[str, str]:
    """The macro's status and the reason for it."""
    unchecked = "" if canary else "; the canary did not report"
    if ended.code is None or ended.stopped:  # no code: we stopped it
        return "stopped early", f"hit the {ended.stopped} limit{unchecked}"
    if ended.code != 0:
        how = f"crash (signal {-ended.code})" if ended.code < 0 else f"exit code {ended.code}"
        return "failed", how + unchecked
    if not canary:
        return "not checked", "the canary did not report"
    if not watched.ended:
        return "failed", "the watcher's End() was not reached"
    if watched.events == 0:
        return "no events", "no event was processed"
    if watched.events < asked:
        return "cut short", f"{watched.events} of {asked} events"
    return "ran", f"{watched.events} events"


def coverage(
    packages: list[str], watched: Watched, install: Path, libraries: dict[str, list[str]], classes: dict[str, str]
) -> dict[str, str]:
    """Each built package's status. One of its libraries loaded counts as loaded; a release copy of any of them
    outweighs that. A package with no libraries reads "not loaded"."""
    ran = set(watched.ran.values())
    result = {}
    for package in packages:
        places = {run.where_loaded(name, watched.libs, install) for name in libraries.get(package, [])}
        modules = {cls for cls, owner in classes.items() if owner == package}
        if places - {"ours", "not loaded"}:
            result[package] = "release copy"
        elif "ours" not in places:
            result[package] = "not loaded"
        elif modules & ran:
            result[package] = "ran"
        elif modules:
            result[package] = "loaded, no module seen running"
        else:
            result[package] = "loaded, a library"
    return result


def trimmed_copy(src: Path, dst: Path, cap: int = LOG_CAP) -> bool:
    """Copy a log, keeping only its start and end past `cap` bytes; True when something was cut."""
    with open(src, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size <= cap:
            with open(dst, "wb") as out:
                shutil.copyfileobj(f, out)
            return False
        with open(dst, "wb") as out:
            out.write(f.read(cap // 2))
            out.write(f"\n[csdebug: {size - cap} bytes cut]\n".encode())
            f.seek(size - (cap - cap // 2))
            out.write(f.read(cap - cap // 2))
    return True


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def _run(spec: JobSpec, work: Path, result: dict) -> None:
    """Run the macro in `work` and fill `result` as each part is known."""
    out, source = Path(spec.out), Path(spec.source)
    snapshot = Path(spec.snapshot).resolve()  # /proc/self/maps names libraries by their real paths
    built = json.loads((snapshot / "build.json").read_text(encoding="utf-8"))
    checked = [p for p, one in built["packages"].items() if one["state"] == "built"]
    install = snapshot / "install"
    for name, lines in spec.lists.items():
        (work / name).write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    stack_env = stack.stack_env(built["release"])
    env = run.run_env(stack_env, install, work, install / "lib" / build.CANARY_LIB)
    # run_env put the install's include first; the macro's own folders go between it and the stack's
    first, _, rest = env["ROOT_INCLUDE_PATH"].partition(":")
    includes = [first, str(Path(spec.macro).parent), str(Path(spec.macros) / "common")]
    env["ROOT_INCLUDE_PATH"] = ":".join(includes + ([rest] if rest else []))
    env["CSDEBUG_WATCHER"] = str(install / "lib" / build.WATCHER_LIB)
    env["CSDEBUG_WATCH_FILE"] = str(work / WATCH_FILE)
    start = Path(build.__file__).resolve().with_name("start.C")
    command = ["root.exe", "-b", "-q", str(start), f"{spec.macro}({spec.arguments})"]
    try:
        ended = guarded(command, work, env, work / ROOT_LOG, spec.seconds, spec.memory_mib)
    finally:
        for path in [work / ROOT_LOG, work / WATCH_FILE, *sorted(work.glob("ubsan.*"))]:
            if path.is_file():
                result["cut"] |= trimmed_copy(path, out / path.name, LOG_CAP)
    result["peak_mib"] = ended.peak_mib
    watched = read_watch(_text(out / WATCH_FILE))
    result["events"] = watched.events
    ubsan, result["capped"] = run.read_logs(work)
    stdout = _text(out / ROOT_LOG)  # the capped copy: the whole log may not fit in memory
    canary = any(run.CANARY_REPORT.search(text) for text in ubsan)
    status, reason = macro_status(canary, ended, watched, spec.events)
    if errors := [line for line in stdout.splitlines() if line.startswith("CSDEBUG_ERROR ")]:
        reason += f"; {errors[0]}"  # start.C says why it could not watch
    (stdout, *ubsan), unnamed = named([stdout, *ubsan], stack_env)
    reason = "; ".join([reason, *unnamed])
    reports = run.fallback_reports(stdout)
    for text in ubsan:
        reports.extend(report.parse_ubsan(text))
    roots = run.roots_of(source, checked)._replace(checkout=str(Path(spec.prefix).resolve()))
    kept, quieted = report.quiet(reports)
    rows = report.group(kept, roots, set(built["mixed"]))
    result["findings"] = to_json([row.finding for row in rows])["findings"]
    result["rows"] = [row.to_json() for row in rows]
    result["quieted"] = dict(quieted)
    # every package, for a module whose base class is in one that failed to build; the checked first
    classes = layout.module_classes(source, list(dict.fromkeys([*checked, *built["packages"]])))
    libraries = {p: layout.libraries(source, p) for p in checked}
    result["packages"] = coverage(checked, watched, install, libraries, classes)
    result["packages"].update({p: "did not build" for p in built["packages"] if p not in checked})
    result["status"], result["reason"] = status, reason  # last: trouble above leaves it "failed"


def run_job(spec: JobSpec) -> int:
    """0 whenever result.json was written, whatever happened to the macro."""
    result = {"name": spec.name, "status": "failed", "reason": "", "events": 0, "asked": spec.events, "seconds": 0}
    result |= {"peak_mib": 0, "capped": False, "cut": False, "packages": {}, "rows": [], "findings": [], "quieted": {}}
    started = time.monotonic()
    try:
        out = Path(spec.out)
        out.mkdir(parents=True, exist_ok=True)
        # a job condor lost is run again: nothing of the earlier try may pass for this one's
        for old in [out / "result.json", out / ROOT_LOG, out / WATCH_FILE, *out.glob("ubsan.*")]:
            old.unlink(missing_ok=True)
        try:
            scratch = os.environ.get("_CONDOR_SCRATCH_DIR") or None
            work = Path(tempfile.mkdtemp(prefix="csdebug-", dir=scratch))
            try:
                _run(spec, work, result)
            finally:
                shutil.rmtree(work, ignore_errors=True)
        except Exception as e:  # whatever it is, the report must hear of it
            result["reason"] = f"{type(e).__name__}: {e}"
        result["seconds"] = round(time.monotonic() - started, 3)
        part = out / "result.json.part"
        part.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        part.replace(out / "result.json")
    except (OSError, ValueError, TypeError) as e:
        print(f"full job: cannot write the result of {spec.name}: {e}", file=sys.stderr)
        return 1
    return 0


def run_jobs(paths: list[Path], budget: float = 8 * 3600) -> int:
    """The specs' macros one after another; 0 when every one has a result.json, 2 when a spec can't be read.

    A spec with a result is left alone, and one an earlier try started goes last: it may be what killed the job. A
    macro starts only when its time limit still fits the budget; the first one always starts.
    """
    specs = []
    for path in paths:
        try:
            specs.append(JobSpec(**json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError, TypeError) as e:
            print(f"full job: cannot read the spec {path}: {e}", file=sys.stderr)
            return 2
    started = time.monotonic()
    waiting = [spec for spec in specs if not (Path(spec.out) / "result.json").exists()]
    waiting.sort(key=lambda spec: (Path(spec.out) / "started").exists())
    first = True
    for spec in waiting:
        if not first and spec.seconds > budget - (time.monotonic() - started):
            continue
        first = False
        try:
            Path(spec.out).mkdir(parents=True, exist_ok=True)
            (Path(spec.out) / "started").touch()
            run_job(spec)
        except Exception as e:  # the next one still runs
            print(f"full job: {spec.name}: {type(e).__name__}: {e}", file=sys.stderr)
    return 0 if all((Path(spec.out) / "result.json").exists() for spec in specs) else 1
