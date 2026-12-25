"""clang-analyzer over KFParticle_sPHENIX, reported against an accepted baseline.

    csdebug sweep [--accept] [--baseline PATH] [FILE.cc ...]

Run from the checkout root, by hand (never from a hook). It runs clang_tidy.py's pipeline with only the clang-analyzer-*
checks, which follow paths through the code (null dereferences, use-after-free, leaks, uninitialised reads), and
compares the hits with the baseline. A hit's key is (file, checks, message) without the line, so a hit whose line
moved is not new. It prints:
  - each new hit as "path:line:col: warning: message [checks]", the form VS Code's $gcc problem matcher reads;
  - "fixed: ..." for baseline hits gone, "not checked: ..." for baseline hits it could not look for;
  - under each new hit, the analyzer's path(s) to it: its note: lines, indented;
  - "sweep: N new, M fixed, K accepted, F files failed to compile, took Ts" on stderr (K: baseline hits found
    again, not the baseline's size).
Every full run (no files named) also writes <baseline>.last.json beside the baseline: each hit as a static
finding (csdebug/finding.py, its paths as the evidence) beside the run's own fields.
--accept stores this run's hits as the baseline; it refuses when a file failed to compile. The baseline is never
changed otherwise. It records the release it was made with: a run with another release warns, and --accept is then
refused before the analysis (a baseline that records none is accepted into, and a full run gives it one). Exit 0 when
the sweep ran (whatever it found), 2 when it could not.
"""

import argparse
import json
import re
import shutil
import sys
import time
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from csdebug import compile_commands, makefile_am, stack
from csdebug.clang_tidy import Diagnostic, Note, analyze, check_checkout
from csdebug.finding import LINE_NUMBER, Finding, from_json, to_json

Key = tuple[str, str, str]  # (path, checks joined by ",", message with line numbers normalised)
# the leading -* drops the repo's list: only the analyzer runs. Padding is dropped (Brent, 2026-12-13): struct layout,
# not a bug, and it fired on the one-per-module KFParticle_Config.
CHECKS = "-*,clang-analyzer-*,-clang-analyzer-optin.performance.Padding"


def key(d: Diagnostic) -> Key:
    return (d.path, ",".join(d.checks), LINE_NUMBER.sub("line N", d.message))


def count(diagnostics: Iterable[Diagnostic]) -> Counter[Key]:
    """The analyzer warnings only: compile errors are failures, not hits, and other checks belong to clang_tidy.py."""
    return Counter(
        key(d) for d in diagnostics if d.level == "warning" and any(c.startswith("clang-analyzer-") for c in d.checks)
    )


class Diff(NamedTuple):
    new: Counter[Key]
    fixed: Counter[Key]
    unchecked: Counter[Key]


def _only(hits: Counter[Key], checked: set[str] | None) -> Counter[Key]:
    return hits if checked is None else Counter({k: n for k, n in hits.items() if k[0] in checked})


def diff(baseline: Counter[Key], current: Counter[Key], checked: set[str] | None, failed: set[str]) -> Diff:
    """checked: None on a full run, else the .cc files of a subset run (a header's hits can't be pinned to one .cc,
    so a subset run compares no header). When any file failed to compile, no hit is reported fixed: an error is
    reported where it is (often a header), not in the .cc whose analysis it stopped, so which files were analysed
    is unknown. The hits gone are then unchecked."""
    baseline, current = _only(baseline, checked), _only(current, checked)
    gone = baseline - current
    if failed:
        return Diff(current - baseline, Counter(), gone)
    return Diff(current - baseline, gone, Counter())


def accept(baseline: Counter[Key], current: Counter[Key], checked: set[str] | None) -> Counter[Key]:
    if checked is None:
        return Counter(current)
    kept = Counter({k: n for k, n in baseline.items() if k[0] not in checked})
    return kept + _only(current, checked)


class Baseline(NamedTuple):
    hits: Counter[Key]
    release: str | None  # None: unknown, some hits are from before baselines recorded it


def load(path: Path) -> Baseline | None:
    """None when there is no baseline yet. A file that exists but can't be read is an error, never "no baseline":
    that would report every hit as new, and the next --accept would overwrite the triage."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("hits"), list):
            raise ValueError("not a version 1 baseline")
        release = data.get("release")
        if "release" in data and not (isinstance(release, str) and release):
            raise ValueError(f"bad release {release!r}")
        hits: Counter[Key] = Counter()
        for h in data["hits"]:
            fields = (h["file"], h["check"], h["message"])
            if (
                not all(isinstance(f, str) for f in fields) or type(h["count"]) is not int or h["count"] < 1
            ):  # bool is an int
                raise ValueError(f"bad entry {h!r}")
            hits[fields] += h["count"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"baseline {path} is unreadable ({e}); fix or delete it") from None
    return Baseline(hits, release)


def _write(path: Path, data: dict) -> None:
    """A JSON file, its folder made; a failure is a RuntimeError naming the path (exit 2), not a traceback."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")
    except OSError as e:
        raise RuntimeError(f"cannot write {path}: {e.strerror or e}") from None


def save(path: Path, hits: Counter[Key], release: str | None) -> None:
    rows = [{"file": f, "check": c, "message": m, "count": n} for (f, c, m), n in sorted(hits.items())]
    _write(path, {"version": 1} | ({"release": release} if release else {}) | {"hits": rows})


def summary(d: Diff, accepted: int, failed: int, seconds: float) -> str:
    new, fixed = sum(d.new.values()), sum(d.fixed.values())
    return (
        f"sweep: {new} new, {fixed} fixed, {accepted} accepted, {failed} files failed to compile, took {seconds:.0f}s"
    )


def note_lines(paths: list[tuple[Note, ...]]) -> list[str]:
    """The analyzer's explanation of a hit, indented under it: one path as is, several numbered."""
    rows: list[str] = []
    for i, path in enumerate(paths, 1):
        if len(paths) > 1:
            rows.append(f"  path {i} of {len(paths)}:")
        rows += [f"    {n.path}:{n.line}:{n.col}: note: {n.message}" for n in path]
    return rows


def last_run(path: Path) -> Path:
    return path.with_name(path.stem + ".last.json")


def _write_last_run(
    path: Path,
    package: str,
    release: str,
    files: list[str],
    not_built: list[str],
    failed: set[str],
    failed_built: set[str],
    seconds: float,
    diagnostics: list[Diagnostic],
    paths: dict[Diagnostic, list[tuple[Note, ...]]],
) -> None:
    """Every hit of this run as a static finding, its paths as the evidence (the baseline keeps keys and counts
    only), beside the run's own fields."""
    findings = [
        Finding("static", d.path, d.line, d.col, ",".join(d.checks), d.message, tuple(paths.get(d, [])))
        for d in sorted(diagnostics, key=lambda d: (d.path, d.line, d.col))
        if count([d])
    ]
    data = to_json(findings)
    data = {
        "version": data["version"],
        "package": package,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "files": files,
        "not_built": not_built,
        "failed": sorted(failed),
        "failed_built": sorted(failed_built),  # errors from the built files' run: these stop the done-check
        "release": release,
        "seconds": round(seconds, 1),
        "findings": data["findings"],
    }
    _write(path, data)


def _line(k: Key, n: int) -> str:
    path, checks, message = k
    return f"{path}: {message} [{checks}]" + (f" (x{n})" if n > 1 else "")


def _relative(repo: Path, name: str) -> str:
    """A file argument as the repo-relative POSIX path the diagnostics use; a file that is not there is an error,
    never a run that finds nothing."""
    path = (repo / name).resolve()
    if not path.is_file() or not path.is_relative_to(repo.resolve()):
        raise RuntimeError(f"{name} is not a file in this checkout (give its path from the checkout root)")
    return path.relative_to(repo.resolve()).as_posix()


def _env(release: str) -> dict[str, str]:
    return stack.stack_env(release)


def _check_release(path: Path, baseline: Baseline | None, release: str, accepting: bool) -> None:
    """Warns when the baseline's release is unknown or another; refuses to accept over another."""
    if baseline is None:
        return
    old = baseline.release
    if old is None:
        print(
            f"sweep: baseline {path} records no release; this run uses {release} (a full --accept records it)",
            file=sys.stderr,
        )
    elif old != release:
        print(
            f"sweep: baseline {path} was made with {old}, this run uses {release}: "
            "new and fixed hits may come from the release change",
            file=sys.stderr,
        )
        if accepting:
            raise RuntimeError(
                f"not accepting: the baseline was made with {old}, this run uses {release}; "
                f'pin SPHENIX_RELEASE = "{old}" in config.local.toml to compare, '
                f"or move the baseline aside to start one for {release}"
            )


def baseline_path(repo: Path, package: str) -> Path:
    """One baseline per package and checkout, e.g. .../sweep/offline__packages__trackreco.json."""
    return compile_commands.out_dir(repo) / "sweep" / (package.replace("/", "__") + ".json")


def migrate(repo: Path) -> str | None:
    """Moves the KFP baseline and last-run file from where the KFP-only sweep kept them, once; never overwrites."""
    old = compile_commands.out_dir(repo) / "sweep-baseline.json"
    new = baseline_path(repo, compile_commands.KFP)
    moves = [(o, n) for o, n in ((old, new), (last_run(old), last_run(new))) if o.exists()]
    if not moves:
        return None
    if any(n.exists() for n in (new, last_run(new))):
        raise RuntimeError(f"both {old} and {new} exist: keep one (delete or rename the other), then run again")
    new.parent.mkdir(parents=True, exist_ok=True)
    for o, n in moves:
        shutil.move(o, n)
    return f"sweep: moved the KFP baseline from {old} to {new}"


def _package(repo: Path, given: str | None, named: list[str]) -> str:
    if given is not None:
        package = _relative_dir(repo, given)
    elif named:
        folders = {f.rsplit("/", 1)[0] if "/" in f else "." for f in named}
        if len(folders) > 1:
            raise RuntimeError(f"the files are in several folders ({', '.join(sorted(folders))}): one package per run")
        package = folders.pop()
    else:
        package = compile_commands.KFP
    if not (repo / package / "Makefile.am").is_file():
        raise RuntimeError(f"{package} has no Makefile.am, so it is not a package")
    for f in named:
        if (f.rsplit("/", 1)[0] if "/" in f else ".") != package:
            raise RuntimeError(f"{f} is not in the package {package}")
    return package


def _relative_dir(repo: Path, name: str) -> str:
    path = (repo / name).resolve()
    if not path.is_dir() or not path.is_relative_to(repo.resolve()):
        raise RuntimeError(f"{name} is not a folder in this checkout (give its path from the checkout root)")
    return path.relative_to(repo.resolve()).as_posix()


def packages(repo: Path) -> list[str]:
    """Every folder of the checkout with a Makefile.am and at least one .cc directly in it."""
    found = (
        m.parent for m in repo.rglob("Makefile.am") if not any(p.startswith(".") for p in m.relative_to(repo).parts)
    )
    return sorted(f.relative_to(repo).as_posix() for f in found if any(f.glob("*.cc")))


def status(repo: Path, package: str) -> str:
    """One line on where a package stands, from its last-run and baseline files only (no analysis)."""
    path = last_run(baseline_path(repo, package))
    if not path.exists():
        return f"{package}  never run"
    try:
        run_ = json.loads(path.read_text(encoding="utf-8"))
        found = Counter(f.key for f in from_json(run_))
        files, failed, not_built, finished = run_["files"], run_["failed"], run_["not_built"], run_["finished"]
    except (OSError, ValueError, KeyError, TypeError):
        return f"{package}  last run unreadable ({path})"
    releases = ""
    try:
        hits = Counter({k[1:]: n for k, n in found.items()})  # the baseline's keys: (file, checks, message)
        baseline = load(baseline_path(repo, package))
        new = sum((hits - (baseline.hits if baseline else Counter())).values())
        if baseline and baseline.release and baseline.release != (used := run_.get("release")):
            releases = f" (made with {baseline.release}, this run used {used})"
    except RuntimeError:
        new = "?"  # the baseline is unreadable; the sweep itself names it
    line = (
        f"{package}  {len(files)} files, {len(failed)} failed, {len(not_built)} not built, "
        f"{sum(hits.values())} hits, {new} new since baseline{releases}, run {finished}"
    )
    from csdebug import audit, cases  # here, not at the top: audit and cases import this module

    try:
        m = audit.match(audit.load(audit.audit_path(package)), found)
        reasons = audit.done_reasons(run_, cases.read_result(), m)
    except RuntimeError as e:
        return f"{line}, {e}"
    done = ", done" if not reasons else f", not done: {reasons[0]}"
    blind = sum(e.get("flagged") is False for e in cases.load_expected().values())  # beside every 0 hits
    return f"{line}, {audit.without_verdict(m, found)} without verdict, {blind} blind spots{done}"


def run(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="csdebug sweep")
    ap.add_argument("--package")
    ap.add_argument("--list-packages", action="store_true")
    ap.add_argument("--accept", action="store_true")
    ap.add_argument("--baseline", type=Path)
    ap.add_argument("files", nargs="*")
    args = ap.parse_args(argv)

    repo = Path.cwd()
    check_checkout(repo)
    if args.list_packages:
        for package in packages(repo):
            print(status(repo, package))
        return 0
    named = [_relative(repo, f) for f in args.files]
    pkg = _package(repo, args.package, named)
    files = named or compile_commands.package_sources(repo, pkg)
    checked = set(named) if named else None
    if args.baseline is not None and not args.baseline.is_absolute():
        raise RuntimeError(f"--baseline {args.baseline} must be an absolute path")
    if args.baseline is None and pkg == compile_commands.KFP and (moved := migrate(repo)):
        print(moved, file=sys.stderr)
    path = args.baseline or baseline_path(repo, pkg)
    makefile = makefile_am.clean((repo / pkg / "Makefile.am").read_text(encoding="utf-8", errors="replace"))
    not_built = [f for f in files if not makefile_am.is_built(f.rsplit("/", 1)[-1], makefile)]
    baseline = load(path)  # before the slow part: a corrupt baseline stops the run at once
    release = stack.release()  # once: the stack's ana link can move during a run
    _check_release(path, baseline, release, args.accept)
    env = _env(release)
    flags, unknown = makefile_am.cppflags(makefile, env)

    start = time.monotonic()

    def run(group: list[str]) -> tuple[list[Diagnostic], dict]:
        if not group:
            return [], {}
        found, _, notes = analyze(repo, group, CHECKS, re.escape(pkg), extra=flags, env=env)
        return found, notes

    # the not-built files apart: an error they cause in a header must not stop --accept
    built, paths = run([f for f in files if f not in not_built])
    dead, dead_paths = run(not_built)
    diagnostics = list(dict.fromkeys(built + dead))
    paths = dead_paths | paths
    seconds = time.monotonic() - start
    failed = {d.path for d in diagnostics if d.level == "error"}
    failed_built = {d.path for d in built if d.level == "error"}
    current = count(diagnostics)
    old = baseline.hits if baseline else Counter()
    d = diff(old, current, checked, failed)

    # which of N identical hits is the new one is unknowable; print the last d.new[k] of them, in line order
    left, shown = Counter(d.new), []
    for h in sorted((h for h in diagnostics if left[key(h)]), key=lambda h: (h.path, -h.line, -h.col)):
        if left[key(h)] > 0:
            left[key(h)] -= 1
            shown.append(h)
    for h in sorted(shown, key=lambda h: (h.path, h.line, h.col)):
        print(f"{h.path}:{h.line}:{h.col}: warning: {h.message} [{','.join(h.checks)}]")
        for row in note_lines(paths.get(h, [])):
            print(row)
    for f in not_built:
        print(f"not built: {f}")
    for k, n in sorted(d.fixed.items()):
        print("fixed: " + _line(k, n))
    for k, n in sorted(d.unchecked.items()):
        print("not checked: " + _line(k, n))
    for f in sorted(failed):
        print(f"sweep: {f} failed to compile, so it was not analysed", file=sys.stderr)
    for flag in unknown:
        print(f"sweep: flag not understood in {pkg}/Makefile.am: {flag}", file=sys.stderr)
    if checked is not None:
        print("sweep: subset run, header hits not compared", file=sys.stderr)
    if baseline is None:
        print("sweep: no baseline yet, every hit is new (run with --accept to keep them)", file=sys.stderr)
    kept = sum(_only(old, checked).values()) - sum(d.fixed.values()) - sum(d.unchecked.values())
    print(summary(d, kept, len(failed), seconds), file=sys.stderr)
    if checked is None:  # a full run only: the write-up reads this file, a few files must not replace it
        _write_last_run(
            last_run(path), pkg, release, files, not_built, failed, failed_built, seconds, diagnostics, paths
        )

    if args.accept:
        if failed_built:
            raise RuntimeError(
                f"not accepting: {', '.join(sorted(failed_built))} failed to compile, their hits are unknown"
            )
        hits = accept(old, current, checked)
        # a subset run keeps the other files' hits unchecked: their unknown release stays unknown
        save(path, hits, release if checked is None or baseline is None else baseline.release)
        print(f"sweep: accepted {sum(hits.values())} hits into {path}", file=sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    try:
        return run(argv)
    except (RuntimeError, ValueError) as e:  # ValueError: a bad config.local.toml (settings.load_config)
        print(f"sweep: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
