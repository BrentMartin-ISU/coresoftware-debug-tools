"""`csdebug full report`: the results of a full run's macros merged into report.md and findings.json.

A report is final with --final, when every submitted macro has a result, or once the run folder holds `ended`. Only a
final one calls a macro lost, and only a final one of a run that built updates history.json and last-full.
"""

import json
import re
import sys
from argparse import Namespace
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import NamedTuple

from csdebug import audit, compile_commands, settings
from csdebug.clang_tidy import check_checkout
from csdebug.finding import Finding, Key, from_json, to_json

# best first
PACKAGE_STATUS = (
    "ran",
    "loaded, a library",
    "loaded, no module seen running",
    "release copy",
    "not loaded",
    "did not build",
)
LOADED = PACKAGE_STATUS[:3]
TESTED = PACKAGE_STATUS[:2]  # these say what was tested
TO_COME = "still to come"
NAMED = 3  # macros named for a package, and checkout frames shown for a finding
UNSEEN = (
    "This tool cannot see logic bugs, use after free, leaks, uninitialised reads, "
    "or writes past the end of heap arrays."
)


class Result(NamedTuple):  # what the report reads of a result.json
    status: str
    reason: str
    events: int
    seconds: float
    packages: dict[str, str]
    findings: list[Finding]
    rows: list[dict]  # parallel to findings
    cut: bool
    capped: bool
    quieted: dict[str, int]  # reports taken out as known noise, by rule


class Macro(NamedTuple):
    path: str  # in the macros repository
    status: str
    reason: str
    number: int | None  # of its input run
    result: Result | None  # None: none that can be read


@dataclass
class Found:
    """One finding, with what every macro that hit it adds."""

    finding: Finding
    package: str | None  # None: outside every package
    macros: dict[str, int] = field(default_factory=dict)  # path -> count
    modules: set[str] = field(default_factory=set)
    lines: set[int] = field(default_factory=set)
    suspect: bool = False
    new: bool = False
    verdict: str = ""
    frames: list[str] = field(default_factory=list)


class Package(NamedTuple):
    status: str
    only: list[Macro]  # where it reached the status, when no macro that ended "ran" did
    tested: list[Macro]  # ended "ran" with it run, or loaded as a library


class Merged(NamedTuple):
    rundir: Path
    run: dict
    final: bool
    build: dict | None
    problem: str  # why build.json could not be read
    unfinished: list[str]  # these two: only without a build
    failed: list[str]
    macros: list[Macro]
    findings: list[Found]  # new first, then by package
    packages: dict[str, Package]
    since: str | None  # the run that "new" is measured against
    notes: list[str]
    last_full: str  # what F/last-full holds once this report is written
    old: list[str]  # snapshots no kept run uses


def _full(rundir: Path) -> Path:
    return rundir.parent.parent


def _load(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} does not hold an object")
    return data


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def _write(path: Path, text: str) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(text, encoding="utf-8", newline="\n")
    part.replace(path)


def _write_json(path: Path, data: dict) -> None:
    _write(path, json.dumps(data, indent=2) + "\n")


def _result(path: Path) -> Result:
    """ValueError and the like when it cannot be read."""
    data = _load(path)
    findings = from_json({"version": 1, "findings": data["findings"]})
    rows = [
        {
            "count": int(row["count"]),
            "modules": [str(m) for m in row["modules"]],
            "lines": [int(n) for n in row["lines"]],
            "suspect": bool(row["suspect"]),
        }
        for row in data["rows"]
    ]
    if len(rows) != len(findings):
        raise ValueError("findings and rows differ in length")
    return Result(
        status=str(data["status"]),
        reason=str(data["reason"]),
        events=int(data["events"]),
        seconds=float(data["seconds"]),
        packages={str(k): str(v) for k, v in data["packages"].items()},
        findings=findings,
        rows=rows,
        cut=bool(data.get("cut")),
        capped=bool(data.get("capped")),
        quieted={str(k): int(v) for k, v in data.get("quieted", {}).items()},
    )


def _spec(rundir: Path, name: str) -> tuple[str, str]:
    """The macro's path in the macros repository and the folder its libraries were compiled from."""
    try:
        spec = _load(rundir / "jobs" / f"{name}.json")
        return Path(spec["macro"]).relative_to(spec["macros"]).as_posix(), str(spec["prefix"])
    except (OSError, ValueError, KeyError, TypeError):
        return name.replace("__", "/") + ".C", ""


def _macro(rundir: Path, run: dict, name: str, final: bool) -> Macro:
    path, number = _spec(rundir, name)[0], run.get("inputs", {}).get(name)
    file = rundir / "results" / name / "result.json"
    if not file.exists():
        status, reason = ("lost", "no result") if final else (TO_COME, "")
        return Macro(path, status, reason, number, None)
    try:
        result = _result(file)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return Macro(path, "failed", f"result.json cannot be read ({type(e).__name__}: {e})", number, None)
    return Macro(path, result.status, result.reason, number, result)


def _build(rundir: Path) -> tuple[dict | None, str]:
    path = _full(rundir) / "snapshots" / rundir.name / "build.json"
    if not path.exists():
        return None, ""
    try:
        data = _load(path)
        if not all(isinstance(one["state"], str) for one in data["packages"].values()):
            raise ValueError("a package without a state")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return None, f"build.json cannot be read: {e}"
    return data, ""


def _left(rundir: Path) -> tuple[list[str], list[str]]:
    """The packages a build that did not finish left unfinished, and those that failed."""
    try:
        packages = _load(_full(rundir) / "cache" / "state.json")["packages"]
        states = {name: one["state"] for name, one in packages.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [], []
    unfinished, failed = (sorted(p for p, s in states.items() if s == wanted) for wanted in ("unfinished", "failed"))
    return unfinished, failed


def _package_of(file: str, packages: Iterable[str]) -> str | None:
    return max((p for p in packages if file.startswith(p + "/")), key=len, default=None)


def _checkout_frames(finding: Finding, prefix: str) -> list[str]:
    """The first few frames of the evidence that lie in the checkout."""
    if not prefix or not finding.evidence:
        return []
    roots = tuple({prefix.rstrip("/") + "/", str(Path(prefix).resolve()).rstrip("/") + "/"})
    found = []
    for note in finding.evidence[0][1:]:  # the first note is the report itself
        if root := next((r for r in roots if note.path.startswith(r)), None):
            found.append(f"{_code(f'{note.path[len(root) :]}:{note.line}')} in {_code(note.message)}")
    return found[:NAMED]


def _findings(rundir: Path, names: list[str], macros: list[Macro], packages: Iterable[str]) -> list[Found]:
    """One per finding key, however many macros hit it."""
    found: dict[Key, Found] = {}
    for name, macro in zip(names, macros, strict=True):
        if macro.result is None:
            continue
        prefix = _spec(rundir, name)[1]
        for finding, row in zip(macro.result.findings, macro.result.rows, strict=True):
            if (one := found.get(finding.key)) is None:
                one = found[finding.key] = Found(finding, _package_of(finding.file, packages))
                one.frames = _checkout_frames(finding, prefix)
            one.macros[macro.path] = one.macros.get(macro.path, 0) + row["count"]
            one.modules.update(row["modules"])
            one.lines.update(row["lines"])
            one.suspect = one.suspect or row["suspect"]
    return list(found.values())


def _by_package(findings: list[Found]) -> dict[str, list[Found]]:
    """The findings that have an audit file, by package."""
    groups: dict[str, list[Found]] = {}
    for one in findings:
        if one.package:
            groups.setdefault(one.package, []).append(one)
    return groups


def _judge(findings: list[Found], notes: list[str]) -> None:
    """Fill in each finding's verdict from its package's audit file; a draft is not one.

    A verdict match() carries to a new message is not used: every UBSan finding has the same check, and a run sees only
    some of the judged ones, so it could hide a new bug in the same file.
    """
    for package, group in _by_package(findings).items():
        try:
            entries = audit.load(audit.audit_path(package))
        except (RuntimeError, OSError) as e:
            notes.append(f"an audit file cannot be read, its findings count as without a verdict: {_code(str(e))}")
            continue
        # once each: how often one fires varies with the input
        match = audit.match(entries, Counter(one.finding.key for one in group), source="runtime")
        for one in group:
            if entry := match.judged.get(one.finding.key):
                one.verdict = entry.verdict


def _since(rundir: Path) -> tuple[str | None, set[Key]]:
    """The run that "new" is measured against, and its finding keys. A report made again keeps its first choice."""
    try:
        since = _load(rundir / "findings.json")["since"]
    except (OSError, ValueError, KeyError):
        since = _text(_full(rundir) / "last-full")
    if not since or since == rundir.name:
        return None, set()
    try:
        earlier = from_json(_load(_full(rundir) / "runs" / since / "findings.json"))
    except (OSError, ValueError):
        return since, set()
    return since, {finding.key for finding in earlier}


def _status(package: str, state: str, macros: list[Macro]) -> Package:
    """The best status over the macros that ended "ran"; over the others only when none of those loaded it."""
    if state != "built":
        return Package("did not build", [], [])
    seen = [(m, m.result.packages.get(package)) for m in macros if m.result]
    seen = [(m, s) for m, s in seen if s in (*LOADED, "release copy")]
    ran = [(m, s) for m, s in seen if m.status == "ran"]
    best = min((s for _, s in ran or seen), key=PACKAGE_STATUS.index, default="not loaded")
    reached = [m for m, s in ran or seen if s == best]
    return Package(best, [] if ran else reached, reached if ran and best in TESTED else [])


def _next_last_full(rundir: Path, run: dict, final: bool, built: bool) -> str:
    """last-full moves to a finished run of the whole table that built, never back to an older one."""
    current = _text(_full(rundir) / "last-full")
    if final and built and run.get("whole") and rundir.name > current:
        return rundir.name
    return current


def _old_snapshots(rundir: Path, last_full: str) -> list[str]:
    """Snapshots that are not this run's, not the last full run's, and of no run still going."""
    old = []
    for path in sorted((_full(rundir) / "snapshots").glob("*")):
        name = path.name.removesuffix(".part")
        run = _full(rundir) / "runs" / name
        going = run.is_dir() and not (run / "ended").exists()
        if path.is_dir() and name not in (rundir.name, last_full) and not going:
            old.append(path.name)
    return old


def merge(rundir: Path, final: bool = False) -> Merged:
    """Everything the report says, from the run folder; nothing is written."""
    run = _load(rundir / "run.json")
    names = run["submitted"]
    final = final or (rundir / "ended").exists()
    final = final or all((rundir / "results" / name / "result.json").exists() for name in names)
    build, problem = _build(rundir)
    states = {p: one["state"] for p, one in build["packages"].items()} if build else {}
    unfinished, failed = ([], []) if build else _left(rundir)
    macros = [_macro(rundir, run, name, final) for name in names]
    notes: list[str] = []
    findings = _findings(rundir, names, macros, states)
    _judge(findings, notes)
    since, known = _since(rundir)
    for one in findings:
        one.new = not one.verdict and one.finding.key not in known
    findings.sort(key=lambda x: (not x.new, x.package is None, x.package or "", x.finding.file, x.finding.line))
    macros += [Macro(path, one["status"], one["reason"], None, None) for path, one in run["not_submitted"].items()]
    packages = {p: _status(p, state, macros) for p, state in sorted(states.items())}
    last_full = _next_last_full(rundir, run, final, build is not None)
    old = _old_snapshots(rundir, last_full)
    return Merged(
        rundir, run, final, build, problem, unfinished, failed, macros, findings, packages, since, notes, last_full, old
    )


def _md(text: str) -> str:
    """One line that Markdown shows as written."""
    return re.sub(r"([\\`*_\[\]<>#|~&])", r"\\\1", " ".join(text.split()))


def _code(text: str) -> str:
    return "`" + text.replace("`", "'") + "`"


def _codes(names: Iterable[str]) -> str:
    return ", ".join(_code(name) for name in names)


def _many(count: int, what: str) -> str:
    return f"{count} {what}{'' if count == 1 else 's'}"


def _first_line(merged: Merged) -> str:
    if merged.build is None:
        return "the build failed: no macro was run" if merged.final else "the build has not finished"
    ran = sum(m.status == "ran" for m in merged.macros)
    packages = sum(p.status == "ran" and not p.only for p in merged.packages.values())
    unjudged = [one for one in merged.findings if not one.verdict]
    new = sum(one.new for one in unjudged)
    return (
        f"ran {ran} of {_many(len(merged.macros), 'macro')}, {packages} of {_many(len(merged.packages), 'package')}; "
        f"{_many(len(unjudged), 'finding')} without a verdict, {new} of them new"
    )


def _to_come(merged: Merged) -> str:
    """How many macros are not in yet, as a line; empty when all are."""
    count = sum(m.status == TO_COME for m in merged.macros)
    total = len(merged.run["submitted"])
    return f"{count} of {_many(total, 'macro')} still to come" if count and merged.build is not None else ""


def _quieted(merged: Merged) -> str:
    """How many reports each noise rule took out over all macros, as a line; empty when none did."""
    counts = Counter[str]()
    for macro in merged.macros:
        counts.update(macro.result.quieted if macro.result else {})
    return "quieted: " + ", ".join(f"{_md(name)}: {n}" for name, n in sorted(counts.items())) if counts else ""


def _finding_lines(one: Found) -> list[str]:
    f = one.finding
    also = ", ".join(str(n) for n in sorted(one.lines - {f.line}))
    lines = [f"- {_code(f'{f.file}:{f.line}')}{f' (also at {also})' if also else ''}: {_md(f.message)}"]
    lines.append("  - macros: " + ", ".join(f"{_code(path)} ({n})" for path, n in sorted(one.macros.items())))
    if one.modules:
        lines.append(f"  - modules: {_md(', '.join(sorted(one.modules)))}")
    verdict = one.verdict or "none"
    suspect = "; suspect: its package has mixed headers" if one.suspect else ""
    lines.append(f"  - verdict: {verdict}{suspect}")
    return lines + [f"  - at {frame}" for frame in one.frames]


def _findings_section(findings: list[Found]) -> list[str]:
    if not findings:
        return ["## Findings", "", "none", ""]
    lines = []
    for title, new in (("## New findings", True), ("## Other findings", False)):
        group = [one for one in findings if one.new is new]
        if not group:
            continue
        lines += [title, ""]
        package: str | None = ""
        for one in group:
            if one.package != package:
                lines += [""] if package != "" else []
                package = one.package
                lines += [f"### {_md(package) if package else 'outside every package'}", ""]
            lines += _finding_lines(one)
        lines.append("")
    return lines


def _macro_line(macro: Macro) -> str:
    text = f"- {_code(macro.path)}: {macro.status}"
    if macro.reason:
        text += f": {_md(macro.reason)}"
    if macro.result and macro.result.cut:
        text += "; logs cut"
    if macro.result and macro.result.capped:
        text += "; reports capped"
    return text


def _tested(macros: list[Macro]) -> str:
    """What was tested with nothing found, the most events first."""
    tested = sorted(((m.result.events, m) for m in macros if m.result), key=lambda x: (-x[0], x[1].path))
    parts = [
        f"{_many(events, 'event')} of " + (f"run {m.number}" if m.number is not None else _md(m.path))
        for events, m in tested[:NAMED]
    ]
    if len(tested) > NAMED:
        parts.append(f"and {len(tested) - NAMED} more")
    return "nothing found in " + ", ".join(parts)


def _package_line(name: str, package: Package, count: int) -> str:
    says = [_many(count, "finding")] if count else []
    if package.only:
        where = [f"{_code(m.path)} ({m.status})" for m in package.only[:NAMED]]
        if len(package.only) > NAMED:
            where.append(f"and {len(package.only) - NAMED} more")
        says.append("only in " + ", ".join(where))
    elif package.tested and not count:
        says.append(_tested(package.tested))
    return f"- {_code(name)}" + (f": {'; '.join(says)}" if says else "")


def _packages_section(merged: Merged) -> list[str]:
    counts = Counter(one.package for one in merged.findings)
    lines = ["## Packages", ""]
    for status in PACKAGE_STATUS:
        group = [(name, p) for name, p in merged.packages.items() if p.status == status]
        if group:
            lines += [f"### {status} ({len(group)})", ""]
            lines += [_package_line(name, p, counts[name]) for name, p in group]
            lines.append("")
    return lines


def _not_run_section(run: dict) -> list[str]:
    lines = []
    if run["not_run"]:
        lines.append(f"- use a rebuilt package, but were left out: {_codes(run['not_run'])}")
    if run["unreached"]:
        lines.append(f"- rebuilt packages that no macro reaches: {_codes(run['unreached'])}")
    return ["## Affected but not run", "", *lines, ""] if lines else []


def _failed_build(merged: Merged) -> list[str]:
    lines = [_md(merged.problem), ""] if merged.problem else []
    for what, packages in (("unfinished", merged.unfinished), ("failed", merged.failed)):
        lines.append(f"- {what}: {_codes(packages) or 'none recorded'}")
    return lines


def markdown(merged: Merged) -> str:
    lines = [f"# Full run {merged.rundir.name}", "", _first_line(merged), ""]
    if merged.build is None:
        return "\n".join([*lines, *_failed_build(merged)]) + "\n"
    if to_come := _to_come(merged):
        lines += [to_come, ""]
    if quieted := _quieted(merged):
        lines += [quieted, ""]
    lines += [f"- {note}" for note in merged.notes] + ([""] if merged.notes else [])
    lines += _findings_section(merged.findings)
    lines += ["## Macros", "", *map(_macro_line, merged.macros), ""]
    lines += _packages_section(merged)
    lines += _not_run_section(merged.run)
    if merged.old:
        lines += [f"Snapshots that no kept run uses, which can be deleted: {_codes(merged.old)}", ""]
    return "\n".join([*lines, UNSEEN]) + "\n"


def _findings_json(merged: Merged) -> dict:
    rows = [
        {
            "package": one.package,
            "macros": one.macros,
            "modules": sorted(one.modules),
            "lines": sorted(one.lines),
            "suspect": one.suspect,
            "new": one.new,
            "verdict": one.verdict,
        }
        for one in merged.findings
    ]
    return to_json([one.finding for one in merged.findings]) | {"since": merged.since, "rows": rows}


def _entry(old: dict | None, result: Result, run: str) -> dict:
    """A macro's history. One that did not end "ran" covered only part, so it adds to what is known."""
    ran = {p for p, s in result.packages.items() if s == "ran"}
    loaded = {p for p, s in result.packages.items() if s in LOADED}
    seconds = result.seconds
    if old and result.status != "ran":
        ran |= set(old.get("ran", []))
        loaded |= set(old.get("loaded", []))
        seconds = max(seconds, old.get("seconds", 0))
    return {"ran": sorted(ran), "loaded": sorted(loaded), "seconds": seconds, "run": run}


def _update_history(merged: Merged) -> None:
    path = _full(merged.rundir) / "history.json"
    try:
        history = _load(path) if path.exists() else {}
        for macro in merged.macros:
            old = history.get(macro.path)
            if macro.result and not (old and old.get("run", "") > merged.rundir.name):
                history[macro.path] = _entry(old, macro.result, merged.rundir.name)
        _write_json(path, history)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        print(f"full report: history.json is left as it was: {e}", file=sys.stderr)


def _stub(merged: Merged) -> None:
    """An empty audit entry for every finding without one; a finding outside every package has no audit file."""
    today = date.today().isoformat()
    for package, group in sorted(_by_package(merged.findings).items()):
        path = audit.audit_path(package)
        try:
            entries = audit.load(path)
        except (RuntimeError, OSError) as e:
            print(f"full report: nothing added for {package}: {e}", file=sys.stderr)
            continue
        missing = [(key, 1) for key in sorted({one.finding.key for one in group} - {x.key for x in entries})]
        if missing:
            audit.append(path, audit.stub_text(missing, today))
        print(f"entries to fill in added to {path}: {len(missing)}")
    for one in merged.findings:
        if one.package is None:
            print(f"outside every package, not written: {one.finding.file}:{one.finding.line}: {one.finding.message}")


def write_report(rundir: Path, final: bool = False, stub: bool = False) -> int:
    """Write findings.json and report.md; a final report also updates history.json and last-full. 0 when written,
    2 with one line saying why not."""
    try:
        if final:
            (rundir / "ended").touch()
        merged = merge(rundir, final)
        _write_json(rundir / "findings.json", _findings_json(merged))
        _write(rundir / "report.md", markdown(merged))
        if merged.final and merged.build is not None:
            _update_history(merged)
            if merged.last_full == rundir.name:
                _write(_full(rundir) / "last-full", f"{rundir.name}\n")
        for line in filter(None, (_first_line(merged), _to_come(merged))):
            print(line)
        print(rundir / "report.md", flush=True)
        if stub:
            _stub(merged)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"full report: {rundir}: {type(e).__name__}: {' '.join(str(e).split())}", file=sys.stderr)
        return 2
    return 0


def _find(name: str | None) -> Path:
    """The run folder: a path, a run id of the current checkout, or without either its newest run."""
    if name and "/" in name:
        rundir = Path(name).resolve()
    else:
        checkout = Path.cwd()
        check_checkout(checkout)
        runs = settings.ROOT / "out" / compile_commands.out_dir(checkout).name / "full" / "runs"
        name = name or max((p.parent.name for p in runs.glob("*/run.json")), default=None)
        if name is None:
            raise ValueError(f"no run of this checkout in {runs}")
        rundir = runs / name
    if not (rundir / "run.json").is_file():
        raise ValueError(f"no run at {rundir}")
    return rundir


def main(args: Namespace) -> int:
    try:
        rundir = _find(args.run)
    except (OSError, ValueError, RuntimeError) as e:
        print(f"full report: {' '.join(str(e).split())}", file=sys.stderr)
        return 2
    return write_report(rundir, final=args.final, stub=args.stub)
