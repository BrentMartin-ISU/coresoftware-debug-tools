"""`csdebug full run`: what is out of date, which macros that asks for, grouped into condor jobs, and the run folder
and DAG they are submitted from. With --here, a small run on this node instead."""

import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from argparse import Namespace
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from csdebug import compile_commands, settings, stack
from csdebug.clang_tidy import check_checkout
from csdebug.full import cache, inputs, report, source, table
from csdebug.full.job import JobSpec, run_jobs
from csdebug.runtime import layout, run, setup

TABLE = setup.CHAINS / "full" / "macros.toml"
MACROS_URL = "https://github.com/sPHENIX-Collaboration/macros.git"
# the site rejects a condor log elsewhere, and DAGMan's own lie next to the DAG
TMP = Path("/tmp")  # noqa: S108
AT_ONCE = 10  # jobs
JOB_SECONDS = 8 * 3600
BUILD_SECONDS = 6 * 3600
GRACE = 1800  # seconds past the macros' own limits
CALL_SECONDS = 600
UNKNOWN_MACRO = 900  # seconds expected of one that never ran
UNKNOWN_PACKAGE = 120  # and of one never built
HERE_SECONDS = 3600  # expected; a longer run doesn't belong on a shared node


class Choice(NamedTuple):
    macros: list[str]  # to run
    not_run: list[str]  # use a rebuilt package, but were left out
    unreached: list[str]  # rebuilt packages with modules that no macro ran


def cover(packages: set[str], ran: dict[str, set[str]]) -> list[str]:
    """Few macros in which each of the packages that any macro ran, ran: greedy, ties by name."""
    left, chosen = set(packages), []
    while left and ran:
        best = min(ran, key=lambda macro: (-len(ran[macro] & left), macro))
        if not ran[best] & left:
            break
        chosen.append(best)
        left -= ran[best]
    return chosen


def choose(
    changed: set[str], rebuilt: set[str], modules: set[str], history: dict[str, dict[str, list[str]]], main: set[str]
) -> Choice:
    """A changed package with modules: every macro that ran it. A changed library: the main macros that loaded it.
    Packages rebuilt only through a header: a small cover."""
    ran = {macro: set(one["ran"]) for macro, one in history.items()}
    used = {macro: ran[macro] | set(one["loaded"]) for macro, one in history.items()}
    chosen = {macro for macro in history if ran[macro] & changed & modules}
    chosen |= {macro for macro in main & set(history) if set(history[macro]["loaded"]) & (changed - modules)}
    covered = set().union(*(ran[macro] for macro in chosen))
    chosen |= set(cover((rebuilt - changed) & modules - covered, ran))
    not_run = sorted(macro for macro in set(history) - chosen if used[macro] & rebuilt)
    unreached = sorted((rebuilt & modules) - set().union(*ran.values()))
    return Choice(sorted(chosen), not_run, unreached)


def groups(
    specs: list[JobSpec], took: dict[str, float], target: float = 3600, unknown: float = UNKNOWN_MACRO
) -> list[list[JobSpec]]:
    """The macros of each job: those of similar memory together, up to about `target` seconds of expected time."""

    def expected(spec: JobSpec) -> float:
        return took.get(spec.name, unknown)

    jobs: list[list[JobSpec]] = []
    total = 0.0
    for spec in sorted(specs, key=lambda s: (s.memory_mib, -expected(s), s.name)):
        if not jobs or total + expected(spec) > target:
            jobs.append([])
            total = 0.0
        jobs[-1].append(spec)
        total += expected(spec)
    return jobs


def dag(jobs: list[str], build: bool, report: str, rundir: Path, tmp: Path) -> str:
    """The DAG: the build first, each macro job retried once, the report run on this node when all have ended."""
    names = (["build"] if build else []) + jobs
    lines = [f"CONFIG {tmp}/dagman.config"]
    lines += [f"JOB {name} {rundir}/{name}.sub" for name in names]
    if build:
        lines.append(f"PARENT build CHILD {' '.join(jobs)}")
    lines += [f"RETRY {name} 1" for name in jobs]
    # NOOP: no job is submitted, only the script runs
    lines += [f"FINAL report {rundir}/{names[-1]}.sub NOOP", f"SCRIPT POST report {report}"]
    return "".join(f"{line}\n" for line in lines)


def submit_files(
    rundir: Path,
    python: str,
    env: Mapping[str, str],
    jobs: dict[str, list[JobSpec]],
    build: bool,
    tmp: Path,
) -> dict[str, str]:
    """Each job's submit file, by file name."""
    # the clone's Python doesn't start without the submitter's LD_LIBRARY_PATH
    environment = " ".join(f"{key}={env[key]}" for key in ("HOME", "USER", "LD_LIBRARY_PATH") if key in env)

    def text(name: str, arguments: str, cpus: int, memory_mib: int, seconds: int) -> str:
        keys = {
            "universe": "vanilla",
            "executable": python,
            "arguments": f'"-m csdebug full {arguments}"',
            "initialdir": settings.ROOT,
            "getenv": False,
            "environment": f'"{environment}"',
            "should_transfer_files": "NO",
            "request_cpus": cpus,
            "request_memory": memory_mib,
            "allowed_job_duration": seconds,
            "output": rundir / f"{name}.out",
            "error": rundir / f"{name}.err",
            "log": tmp / f"{name}.log",
        }
        return "".join(f"{key} = {value}\n" for key, value in keys.items()) + "queue 1\n"

    files = {"build.sub": text("build", f"build {rundir}", 4, 12 * 1024, BUILD_SECONDS)} if build else {}
    for name, specs in jobs.items():
        paths = " ".join(str(rundir / "jobs" / f"{spec.name}.json") for spec in specs)
        memory = max(spec.memory_mib for spec in specs) + 512
        seconds = max(JOB_SECONDS, *(spec.seconds for spec in specs)) + GRACE
        files[f"{name}.sub"] = text(name, f"job {paths}", 1, memory, seconds)
    return files


def _call(command: list[str], cwd: Path | None = None) -> None:
    """Run git or condor; a RuntimeError saying why when it failed."""
    try:
        done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=CALL_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"{command[0]}: {e}") from None
    if done.returncode != 0:
        why = (done.stderr.strip() or done.stdout.strip())[-500:]
        raise RuntimeError(f"{' '.join(command[:2])} failed (exit {done.returncode}): {why}")


def macros_copy(commit: str) -> Path:
    """The macros repository at the commit, cloned once."""
    dest = settings.ROOT / "out" / "macros" / commit
    if not dest.is_dir():
        part = dest.with_name(commit + ".part")
        shutil.rmtree(part, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        _call(["git", "clone", MACROS_URL, str(part)])
        _call(["git", "-C", str(part), "checkout", commit])
        part.rename(dest)
    return dest


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _write_json(path: Path, data: dict) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    part.replace(path)


class _Plan(NamedTuple):
    build: list[str]  # packages
    retry: list[str]
    choice: Choice | None  # None: the whole set
    seconds: float  # expected of the build


def build_seconds(build: list[str], state: Mapping[str, cache.Entry]) -> float:
    """How long the packages should take: their last times, cache.AT_ONCE of them at a time."""
    times = [(state[p].seconds if p in state else 0) or UNKNOWN_PACKAGE for p in build]
    return max(sum(times) / cache.AT_ONCE, max(times, default=0))


def _plan(
    root: Path,
    files: list[str],
    release: str,
    full: Path,
    args: Namespace,
    macros: table.Table,
    last: dict,
) -> _Plan:
    """What the build will build from `root`, and for --changed or --package which macros that asks for."""
    listed = set(files)
    found = [p for p in source.find_packages(root) if f"{p}/Makefile.am" in listed]
    named = args.package
    if unknown := [p for p in named if p not in found]:
        raise ValueError(f"no package {', '.join(unknown)}")
    packages = cache.buildable(root, found)
    graph = cache.needs(root, packages)
    prints = source.fingerprints(root, files, found, release)
    state = cache.read_state(full / "cache", release) or {}
    retry = [p for p in named if p in state and state[p].state == "failed"]
    build = cache.planned(cache.in_order(graph), graph, state, prints, retry)
    seconds = build_seconds(build, state)
    if not (args.changed or named):
        return _Plan(build, retry, None, seconds)
    old = last.get("packages", {})
    changed = set(named) or {p for p in found if prints[p].own != old.get(p, {}).get("own")}
    modules = set(layout.module_classes(root, found).values())
    main = {path for path, macro in macros.macros.items() if macro.main}
    choice = choose(changed, set(build), modules, _json(full / "history.json"), main)
    return _Plan(build, retry, choice, seconds)


def _arguments(macro: table.Macro, text: str, macros: table.Table, env: dict, known: dict) -> tuple[str, dict]:
    """The macro's arguments and list files, with its input files looked up and found readable."""
    named = [table.PLACEHOLDER.fullmatch(v) for v in macro.args.values() if isinstance(v, str)]
    kinds = [m[3] for m in named if m and m[3]] + list(macro.lists.values())
    files = {kind: inputs.find(macros.runs[macro.input or ""], kind, env, known) for kind in kinds}
    got = table.arguments(macro, table.parameters(text, Path(macro.path).stem) or [], files)
    paths = list(dict.fromkeys(path for found in files.values() for path in found))
    if bad := inputs.unreadable(paths):
        raise inputs.InputError(f"{len(bad)} of {len(paths)} files unreadable, the first {bad[0]}")
    return got


def _specs(
    paths: list[str],
    macros: table.Table,
    copy: Path,
    rundir: Path,
    release: str,
    known: dict[str, list[str]],
) -> tuple[dict[str, JobSpec], dict[str, dict[str, str]]]:
    """(macro path -> spec, macro path -> status and reason of those not submitted)."""
    full = rundir.parent.parent
    env = stack.stack_env(release)
    specs, not_submitted = {}, {}
    for path in paths:
        macro = macros.macros.get(path)
        if macro is None:
            not_submitted[path] = {"status": "not set up", "reason": "no entry in the table"}
            continue
        file = copy / path
        text = file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
        reason = table.problem(macro, text) if file.is_file() else "not in the macros repository"
        if reason:
            not_submitted[path] = {"status": "skipped", "reason": reason}
            continue
        try:
            arguments, lists = _arguments(macro, text, macros, env, known)
        except ValueError as e:  # an InputError too
            not_submitted[path] = {"status": "no input", "reason": str(e)}
            continue
        name = path.removesuffix(".C").replace("/", "__")
        specs[path] = JobSpec(
            name=name,
            macro=str(file),
            macros=str(copy),
            arguments=arguments,
            events=macro.events or 0,
            lists=lists,
            snapshot=str(full / "snapshots" / rundir.name),
            source=str(rundir / "source"),
            prefix=str(full / "cache" / "source"),
            out=str(rundir / "results" / name),
            seconds=int(macro.hours * 3600),
            memory_mib=macro.memory_mib,
        )
    return specs, not_submitted


def _many(count: int, what: str) -> str:
    return f"{count} {what}{'' if count == 1 else 's'}"


def _tell(build: list[str], specs: dict, not_submitted: dict, where: str) -> None:
    print(f"full run: {_many(len(build), 'package')} to build" + (f": {' '.join(build)}" if build else ""))
    print(f"{_many(len(specs), 'macro')} to run:")
    for path in specs:
        print(f"  {path}")
    if not_submitted:
        counts = Counter(one["status"] for one in not_submitted.values())
        print("not run: " + ", ".join(f"{n} {status}" for status, n in sorted(counts.items())))
    print(where, flush=True)


def _prepare(args: Namespace, checkout: Path, full: Path, rundir: Path) -> int:
    """Plan the run and, unless --dry-run, fill its run folder and submit it, or run it with --here."""
    macros = table.load_table(TABLE)
    args.package = list(dict.fromkeys(setup.package_path(checkout, p) for p in args.package))
    last: dict = {}
    if args.changed or args.package:
        if not (full / "last-full").is_file() or not (full / "history.json").is_file():
            raise ValueError(
                "--changed and --package need a full run first: run the whole set first (csdebug full run)"
            )
        rid = (full / "last-full").read_text(encoding="utf-8").strip()
        last = json.loads((full / "snapshots" / rid / "build.json").read_text(encoding="utf-8"))
    release = args.release or cache.saved_state(full / "cache").get("release") or stack.release()
    copy = macros_copy(macros.commit)
    if unknown := [m for m in args.macro if m not in macros.macros and not (copy / m).is_file()]:
        raise ValueError(f"no macro {', '.join(unknown)} in the table or the macros repository")
    if args.dry_run:
        return _submit(args, checkout, full, rundir, macros, copy, release, last)
    rundir.mkdir(parents=True)
    try:
        return _submit(args, checkout, full, rundir, macros, copy, release, last)
    except BaseException:
        if not (rundir / "run.json").exists():  # nothing in it to look at
            shutil.rmtree(rundir, ignore_errors=True)
        raise


def _submit(
    args: Namespace,
    checkout: Path,
    full: Path,
    rundir: Path,
    macros: table.Table,
    copy: Path,
    release: str,
    last: dict,
) -> int:
    if args.dry_run:
        root, frozen = checkout, {"files": source.listed(checkout)}
    else:
        root = rundir / "source"
        frozen = source.freeze(checkout, root)
    plan = _plan(root, frozen["files"], release, full, args, macros, last)
    choice = plan.choice
    if args.macro:
        paths, choice = list(dict.fromkeys(args.macro)), None
    elif choice:
        paths = choice.macros
    else:
        paths = sorted({*table.runnable(copy), *macros.macros})
    known = _json(full / "inputs.json")
    specs, not_submitted = _specs(paths, macros, copy, rundir, release, known)
    if not args.dry_run and known:
        _write_json(full / "inputs.json", known)
    if not specs:
        counts = Counter(one["status"] for one in not_submitted.values())
        why = ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) or "no macro was chosen"
        raise ValueError(f"nothing to run: {why}")
    history = _json(full / "history.json")
    took = {spec.name: history[path]["seconds"] for path, spec in specs.items() if path in history}
    jobs = {f"macros-{i:02d}": group for i, group in enumerate(groups(list(specs.values()), took), 1)}
    locked = (full / "cache" / "lock").exists()
    build_job = bool(plan.build) or locked  # a held lock: the job waits for it
    macro_seconds = sum(took.get(spec.name, UNKNOWN_MACRO) for spec in specs.values())
    where = f"condor: {'1 build job' if build_job else 'no build job'}, {_many(len(jobs), 'macro job')}"
    if args.here:
        where = "on this node, nothing on condor"
    where += f"; expected: build {plan.seconds / 60:.0f} min, macros {macro_seconds / 60:.0f} min in all"
    _tell(plan.build, specs, not_submitted, where)
    if args.here:
        _refuse_here(plan.seconds + macro_seconds, locked)
    if args.dry_run:
        return 0

    told = {
        "id": rundir.name,
        "whole": not (args.changed or args.package or args.macro),
        "commit": frozen["commit"],
        "dirty": frozen["dirty"],
        "release": release,
        "macros_commit": macros.commit,
        "submitted": [spec.name for spec in specs.values()],
        "not_submitted": not_submitted,
        "not_run": choice.not_run if choice else [],
        "unreached": choice.unreached if choice else [],
        "retry": plan.retry,
        # the input run's number, which the report words the events with
        "inputs": {
            spec.name: macros.runs[kind].number if (kind := macros.macros[path].input) else None
            for path, spec in specs.items()
        },
    }
    (rundir / "jobs").mkdir()
    for spec in specs.values():
        _write_json(rundir / "jobs" / f"{spec.name}.json", asdict(spec))
    _write_json(rundir / "run.json", told)
    if args.here:
        return _here(rundir, list(specs.values()))
    try:
        dag_folder = _condor(rundir, jobs, build_job)
    except (OSError, RuntimeError) as e:
        raise RuntimeError(f"{e}; the run folder is left at {rundir}") from None
    print(f"full run: {rundir.name} submitted; DAG in {dag_folder}")
    return 0


def _refuse_here(expected: float, locked: bool) -> None:
    if expected > HERE_SECONDS:
        raise ValueError(
            f"about {expected / 60:.0f} min is too long for a shared node (limit {HERE_SECONDS // 60}): "
            "leave out --here to use condor"
        )
    if locked:
        raise ValueError("another build holds the cache: try again when it has ended, or leave out --here")


def _here(rundir: Path, specs: list[JobSpec]) -> int:
    """Build, then the macros one after another, on this node, then the report. 0 when every macro has a result,
    1 otherwise."""
    os.nice(19)  # the compilers and macros inherit it
    if cache.build_all(rundir) != 0:
        report.write_report(rundir, final=True)
        raise RuntimeError(f"the build failed; the run folder is left at {rundir}")
    code = run_jobs([rundir / "jobs" / f"{spec.name}.json" for spec in specs])
    count = sum((Path(spec.out) / "result.json").is_file() for spec in specs)
    print(f"full run: {rundir.name}: {count} of {_many(len(specs), 'macro')} have a result in {rundir / 'results'}")
    report.write_report(rundir, final=True)
    return code


def _condor(rundir: Path, jobs: dict[str, list[JobSpec]], build_job: bool) -> Path:
    """Write the DAG and submit it. Without a build job, this node makes the run's snapshot first."""
    if not build_job and cache.build_all(rundir) != 0:
        raise RuntimeError("the snapshot could not be made")
    python = str(settings.ROOT / ".venv" / "bin" / "python")
    tmp = TMP / f"csdebug-full-{rundir.name}"
    tmp.mkdir(mode=0o700)  # must be new: in /tmp another user could have made it
    library_path = os.environ.get("LD_LIBRARY_PATH", "")
    after = f"/usr/bin/env LD_LIBRARY_PATH={library_path} {python} -m csdebug full report --final {rundir}"
    for name, text in submit_files(rundir, python, os.environ, jobs, build_job, tmp).items():
        (rundir / name).write_text(text, encoding="utf-8")
    # DAGMan's strict mode stops it for having its log in /tmp
    (tmp / "dagman.config").write_text("DAGMAN_USE_STRICT = 0\n", encoding="utf-8")
    text = dag(list(jobs), build_job, after, rundir, tmp)
    (tmp / "run.dag").write_text(text, encoding="utf-8")
    _call(["condor_submit_dag", "-maxjobs", str(AT_ONCE), str(tmp / "run.dag")])
    return tmp


def main(args: Namespace) -> int:
    try:
        config = settings.load_config()
        if problems := setup.setup_problems(platform.system(), config):
            for problem in problems:
                print(f"full run: {problem}", file=sys.stderr)
            return 2
        checkout = Path.cwd()
        check_checkout(checkout)
        run.refuse_whitespace(checkout)
        full = settings.ROOT / "out" / compile_commands.out_dir(checkout).name / "full"
        return _prepare(args, checkout, full, full / "runs" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
    except (OSError, ValueError, RuntimeError, tomllib.TOMLDecodeError, source.SourceError) as e:
        print(f"full run: {' '.join(str(e).split())}", file=sys.stderr)
        return 2
