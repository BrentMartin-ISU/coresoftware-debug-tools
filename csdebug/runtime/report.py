"""UBSan and libstdc++ assertion reports, read from a run's logs, turned into findings grouped by package.

parse_ubsan reads the reports (a "path:line:col: runtime error: message" line, then its "#N 0x... in ..." frames;
of the vptr check's lines between them only the object's real type is kept). quiet takes out the reports that say
nothing about the checked code, each counted under its rule's name so nothing is dropped silently. group places each
remaining report in the package whose code made it and folds repeats into one row.

Where a report lands: its own location when that is in a checked package (the checkout, or a header the package
installs, read through the install prefix or the release); else the first frame in a checked package (an assertion's
location is always a libstdc++ header, and a null pointer used inside a release header is the caller's); else the
first frame in the checkout; else its own location, outside every package.
"""

import re
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple

from csdebug.clang_tidy import Note
from csdebug.finding import Finding

REPORT = re.compile(r"^(?P<path>\S.*?):(?P<line>\d+):(?P<col>\d+): runtime error: (?P<message>.*)$")
FRAME = re.compile(
    r"^\s*#\d+ 0x[0-9a-fA-F]+ +(?:in )?(?P<func>.*?) ?"
    r"(?:(?P<path>/\S+?):(?P<line>\d+)(?::(?P<col>\d+))?"
    r"|(?P<module>\((?:<unknown module>|[^()\s]+\+0x[0-9a-fA-F]+)\))(?: \(BuildId: [0-9a-fA-F]+\))?)$"
)
REAL_TYPE = re.compile(r"^0x[0-9a-fA-F]+: note: object is of type '(?P<type>.+)'$")  # the vptr check's note
ADDRESS = re.compile(r"0x[0-9a-fA-F]+")
LOADED_VALUE = re.compile(r"\bload of value -?\d+")  # the garbage read changes run to run; the finding does not
MODULE = re.compile(r"(\w+)::(?:process_event|InitRun|End)\(")
ASSERTION = "libstdc++ assertion"
INCLUDED = re.compile(r"/include/(?P<name>(?:[^/]+/)?[^/]+)$")  # <dir>/<name>.h, or <name>.h for include_HEADERS


@dataclass(frozen=True)
class Report:
    file: str
    line: int
    col: int
    message: str
    frames: tuple[Note, ...]  # a frame's message is its function; path "" when the frame names no file
    real: str = ""  # the type the vptr check found at the address; "" when it named none


class Rule(NamedTuple):
    name: str
    why: str
    path: re.Pattern[str]  # searched in the report's own file
    message: re.Pattern[str]  # searched in its (normalised) message
    real: re.Pattern[str] = re.compile("")  # searched in the object's real type


NODE_CAST = r"(?:downcast of|member call on) address 0xADDR which does not point to an object of type '{}'$"
NODE_WHY = (
    "phool makes most nodes as PH(IO)DataNode<PHObject> and code casts them to the type it wants (or back) on purpose; "
    "the object is a data node, so only the template argument differs. What the node holds is not checked"
)

NOISE = (
    Rule(
        "canary",
        "the canary's own report: it proves the checks ran, and the run summary says so",
        re.compile(r"/csdebug/runtime/canary\.cc$"),
        re.compile(""),
    ),
    Rule(
        "phool getClass cast",
        "phool/getClass.h static_casts every I/O node to PHIODataNode<TObject> on purpose (its comment says why); "
        "the vptr check reports that cast and the member call after it at every getClass of an I/O node",
        re.compile(r"/phool/getClass\.h$"),
        re.compile(NODE_CAST.format("PH(?:IO)?DataNode")),
    ),
    Rule(
        "phool node cast",
        NODE_WHY,
        re.compile(""),
        re.compile(NODE_CAST.format("PHDataNode")),
        re.compile(r"^PH(?:IO)?DataNode<"),
    ),
    Rule(  # a PHDataNode is no PHIODataNode: that cast is still reported
        "phool node cast",
        NODE_WHY,
        re.compile(""),
        re.compile(NODE_CAST.format("PHIODataNode")),
        re.compile(r"^PHIODataNode<"),
    ),
)


class Roots(NamedTuple):
    checkout: str  # resolved, as the frames print it
    packages: list[str]  # the checked packages, checkout-relative
    installed: dict[str, str]  # "<dir>/<name>.h" to the checked package that installs it (layout.header_owners)
    sources: dict[str, str]  # the same names to their checkout-relative file (a header installed from a subfolder)


@dataclass(frozen=True)
class Row:
    finding: Finding
    package: str | None  # None: outside every checked package
    count: int  # the reports this row folds together
    modules: tuple[str, ...]  # the Fun4All modules running when they were made, sorted
    suspect: bool  # the package's headers differ from the release's (a mismatch can make false reports)
    lines: tuple[int, ...]  # every line it was made at, sorted: the finding's key and its line name only one

    def to_json(self) -> dict:
        return {
            "count": self.count,
            "modules": list(self.modules),
            "suspect": self.suspect,
            "lines": list(self.lines),
        }


def _message(text: str) -> str:
    return LOADED_VALUE.sub("load of value N", ADDRESS.sub("0xADDR", text))


def _frame(match: re.Match[str]) -> Note:
    if match["path"]:
        return Note(match["path"], int(match["line"]), int(match["col"] or 0), match["func"])
    return Note("", 0, 0, " ".join(p for p in (match["func"], match["module"]) if p))


def parse_ubsan(text: str) -> list[Report]:
    """Every report in a log, in order; lines that are neither a report nor its frames are skipped."""
    reports: list[Report] = []
    head: re.Match[str] | None = None
    frames: list[Note] = []
    real = ""

    def close() -> None:
        if head:
            reports.append(
                Report(
                    head["path"], int(head["line"]), int(head["col"]), _message(head["message"]), tuple(frames), real
                )
            )

    for line in text.splitlines():
        if report := REPORT.match(line):
            close()
            head, frames, real = report, [], ""
        elif note := REAL_TYPE.match(line):
            real = note["type"]
        elif head and (frame := FRAME.match(line)):
            frames.append(_frame(frame))
    close()
    return reports


def quiet(reports: list[Report]) -> tuple[list[Report], Counter[str]]:
    """The reports no NOISE rule matches, and how many each rule took out."""
    kept: list[Report] = []
    counts: Counter[str] = Counter()
    for report in reports:
        rule = next(
            (
                r
                for r in NOISE
                if r.path.search(report.file) and r.message.search(report.message) and r.real.search(report.real)
            ),
            None,
        )
        if rule:
            counts[rule.name] += 1
        else:
            kept.append(report)
    return kept, counts


def package_of(path: str, roots: Roots) -> str | None:
    """The checked package a file belongs to: under it in the checkout, or a header it installs."""
    if path.startswith(roots.checkout.rstrip("/") + "/"):
        relative = path[len(roots.checkout.rstrip("/")) + 1 :]
        return next((p for p in roots.packages if relative.startswith(p + "/")), None)
    if included := INCLUDED.search(path):
        return roots.installed.get(included["name"])
    return None


def module_of(frames: tuple[Note, ...]) -> str:
    """The SubsysReco whose process_event, InitRun or End was running (the first such frame); "" if none."""
    return next((m[1] for f in frames if (m := MODULE.search(f.message))), "")


def _relative(path: str, roots: Roots) -> str:
    """Checkout-relative inside the checkout; a header placed by its install name maps to its package's own file."""
    prefix = roots.checkout.rstrip("/") + "/"
    if path.startswith(prefix):
        return path[len(prefix) :]
    if (included := INCLUDED.search(path)) and (package := roots.installed.get(included["name"])):
        # the install flattens detail/Top.h to Top.h, so only the source map knows the subfolder
        return roots.sources.get(included["name"]) or f"{package}/{included['name'].rsplit('/', 1)[-1]}"
    return path


def place(report: Report, roots: Roots) -> tuple[str, int, int, str | None]:
    """(file, line, col, package) where the report lands; see the module docstring for the order."""
    if (package := package_of(report.file, roots)) and not report.message.startswith(ASSERTION):
        return _relative(report.file, roots), report.line, report.col, package
    named = [f for f in report.frames if f.path]
    for frame in named:
        if package := package_of(frame.path, roots):
            return _relative(frame.path, roots), frame.line, frame.col, package
    prefix = roots.checkout.rstrip("/") + "/"
    if frame := next((f for f in named if f.path.startswith(prefix)), None):
        return _relative(frame.path, roots), frame.line, frame.col, None
    return report.file, report.line, report.col, None


def group(reports: list[Report], roots: Roots, suspect_packages: set[str]) -> list[Row]:
    """One row per finding key, with every line it folds: packages in name order, then outside; inside each, by file
    and line."""
    rows: dict[tuple[str, str, str, str], Row] = {}
    for report in reports:
        file, line, col, package = place(report, roots)
        check = "assert" if report.message.startswith(ASSERTION) else "ubsan"
        evidence = ((Note(report.file, report.line, report.col, report.message), *report.frames),)
        finding = Finding("runtime", file, line, col, check, report.message, evidence)
        module = module_of(report.frames)
        if (old := rows.get(finding.key)) is None:
            suspect = package in suspect_packages
            rows[finding.key] = Row(finding, package, 1, (module,) if module else (), suspect, (line,))
        else:
            modules = tuple(sorted({*old.modules, module} - {""}))
            lines = tuple(sorted({*old.lines, line}))
            rows[finding.key] = Row(old.finding, old.package, old.count + 1, modules, old.suspect, lines)
    return sorted(rows.values(), key=lambda r: (r.package is None, r.package or "", r.finding.file, r.finding.line))
