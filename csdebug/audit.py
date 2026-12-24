"""Verdicts on the analyzer sweep's hits: one audit file per package, matched against its last run.

    csdebug audit --stub offline/packages/trackreco    (in the checkout)
    csdebug audit --rules [PACKAGE ...]               (every package by default)

An audit file, audit/<package>.toml in this repository, holds one [[hit]] per finding key (format: audit/README.md). Brent writes
the verdicts by hand, or Claude drafts them with who = "Claude (draft)" for his review. --stub appends an empty entry
for every hit of the package's last run that has none; it never rewrites what is there. --rules drafts the
verdicts a rule can settle (style checks; a virtual call in a constructor or destructor of a class nothing below
overrides), with who = "rule (draft)": like Claude's drafts, they count as unjudged until Brent confirms them. match() sorts every hit and
entry into one state: judged, needs re-check (more copies than the verdict covers), unjudged, draft, carried (an
entry whose message no longer matches, with exactly one candidate in the same file and check) or orphan (an entry
that matches no hit). Nothing is dropped silently.
"""

import argparse
import json
import re
import sys
import tomllib
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import NamedTuple

from csdebug import sweep
from csdebug.clang_tidy import check_checkout
from csdebug.finding import LINE_NUMBER, Key, from_json

VERDICTS = ("real", "false-alarm", "unsure")
DRAFT = "Claude (draft)"
RULE = "rule (draft)"  # a draft written by --rules; any who ending "(draft)" is not yet a verdict
FIELDS = ("file", "check", "message", "count", "verdict", "reason", "who", "date")
OPTIONAL = {"source": "static"}  # audit files written before findings have no source: they are static
AUDIT = Path(__file__).resolve().parent.parent / "audit"


@dataclass(frozen=True)
class Entry:  # a dataclass, not a NamedTuple: tuple has a count() method
    file: str
    check: str
    message: str
    count: int  # how many identical hits the verdict covers
    verdict: str  # one of VERDICTS, or "" for a stub not judged yet
    reason: str
    who: str
    date: str
    source: str = "static"  # the finding's source (finding.Finding.source)

    @property
    def key(self) -> Key:
        return (self.source, self.file, self.check, self.message)


def audit_path(package: str) -> Path:
    return AUDIT / f"{package}.toml"


def _entry(raw: object) -> Entry:
    """One [[hit]] table, checked; ValueError says what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError("not a table")
    if extra := sorted(set(raw) - set(FIELDS) - set(OPTIONAL)):
        raise ValueError(f"unknown field {', '.join(extra)}")
    if missing := [f for f in FIELDS if f not in raw]:
        raise ValueError(f"missing {', '.join(missing)}")
    if type(raw["count"]) is not int or raw["count"] < 1:
        raise ValueError(f"count must be a whole number of at least 1, not {raw['count']!r}")
    raw = {**OPTIONAL, **raw}
    if bad := [f for f in (*FIELDS, *OPTIONAL) if f != "count" and not isinstance(raw[f], str)]:
        raise ValueError(f"{', '.join(bad)} must be text in quotes")
    if raw["verdict"] not in (*VERDICTS, ""):
        raise ValueError(f"verdict {raw['verdict']!r} is not one of {', '.join(VERDICTS)}")
    if raw["verdict"] and not (raw["reason"] and raw["who"]):
        raise ValueError("a verdict needs a reason and who")
    return Entry(**{**raw, "message": LINE_NUMBER.sub("line N", raw["message"])})


def load(path: Path) -> list[Entry]:
    """The entries of an audit file; [] when there is none. RuntimeError names the file and the bad entry."""
    if not path.exists():
        return []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise RuntimeError(f"{path}: {e}") from None
    if extra := sorted(set(data) - {"hit"}):
        raise RuntimeError(f"{path}: unknown table {', '.join(extra)} (each entry is [[hit]])")
    entries: list[Entry] = []
    for i, raw in enumerate(data.get("hit", []), 1):
        try:
            entry = _entry(raw)
        except ValueError as e:
            raise RuntimeError(f"{path}: entry {i}: {e}") from None
        if any(x.key == entry.key for x in entries):
            raise RuntimeError(f"{path}: entry {i}: a second entry for {entry.file} {entry.check} {entry.message!r}")
        entries.append(entry)
    return entries


class Match(NamedTuple):
    judged: dict[Key, Entry]
    recheck: dict[Key, tuple[Entry, int]]  # the entry, and how many copies the last run has now
    unjudged: Counter[Key]
    drafts: dict[Key, Entry]
    carried: dict[Key, Entry]  # new key -> the entry whose message it replaces
    orphans: list[Entry]


def match(entries: list[Entry], hits: Counter[Key], source: str = "static") -> Match:
    """Sort the hits and the entries of one source (audit files also hold runtime verdicts) into a Match."""
    entries = [x for x in entries if x.source == source]
    by_key = {x.key: x for x in entries}
    judged, recheck, drafts, carried = {}, {}, {}, {}
    unjudged: Counter[Key] = Counter()
    for k, n in hits.items():
        x = by_key.get(k)
        if x is None or not x.verdict:
            unjudged[k] = n
        elif x.who.endswith("(draft)"):
            drafts[k] = x
        elif n > x.count:
            recheck[k] = (x, n)
        else:
            judged[k] = x
    left = [x for x in entries if x.key not in hits]
    # a reworded message (LLVM upgrade): same source, file and check, a hit nobody has an entry for
    candidates = {x.key: [k for k in unjudged if k not in by_key and k[:3] == x.key[:3]] for x in left if x.verdict}
    claims = Counter(k for ks in candidates.values() for k in ks)
    orphans = []
    for x in left:
        ks = candidates.get(x.key, [])
        if len(ks) == 1 and claims[ks[0]] == 1:
            carried[ks[0]] = x
            del unjudged[ks[0]]
        else:
            orphans.append(x)
    return Match(judged, recheck, unjudged, drafts, carried, orphans)


def _key_lines(k: Key) -> list[str]:
    """An entry's key fields; source only when it is not static, so static entries look as they always have."""
    source, file, check, message = k
    values = {"file": file, "check": check, "message": message} | ({"source": source} if source != "static" else {})
    return [f"{f} = {json.dumps(v)}" for f, v in values.items()]


def stub_text(items: Iterable[tuple[Key, int]], today: str) -> str:
    """Empty [[hit]] entries to fill in; json.dumps writes a valid TOML basic string."""
    blocks = []
    for k, n in items:
        lines = _key_lines(k)
        lines += [f"count = {n}", 'verdict = ""', 'reason = ""', 'who = ""', f"date = {json.dumps(today)}"]
        blocks.append("[[hit]]\n" + "\n".join(lines) + "\n")
    return "\n".join(blocks)


# --rules: checks whose hits are style, never a bug, and the virtual-call rule
STYLE = {
    "clang-analyzer-deadcode.DeadStores": "not a bug: a value stored and never read (style)",
    "clang-analyzer-security.FloatLoopCounter": "not a bug: a float loop counter (style)",
}
VIRTUAL_CALL = "clang-analyzer-optin.cplusplus.VirtualCall"
VIRTUAL = re.compile(r"Call to virtual method '(?:[\w:]*::)?(\w+)::(\w+)' during (construction|destruction)")
CLASS = re.compile(r"\b(?:class|struct)\s+(\w+)\s*(?:final\s*)?:\s*([^{;]*)\{")
SOURCES = ("*.h", "*.hh", "*.cc", "*.C")


def _body(text: str, start: int) -> str:
    """The text between the brace at start and its match."""
    depth = 0
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[start : i + 1]
    return text[start:]


def class_index(repo: Path) -> dict[str, list[tuple[str, str]]]:
    """Base class name -> [(derived class, its body)], from every class declaration in the checkout's sources."""
    index: dict[str, list[tuple[str, str]]] = {}
    for pattern in SOURCES:
        for path in repo.rglob(pattern):
            if ".git" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for m in CLASS.finditer(text):
                for part in m[2].split(","):
                    words = [
                        w
                        for w in re.sub(r"<.*", "", part).split()
                        if w not in ("public", "protected", "private", "virtual")
                    ]
                    if words:
                        index.setdefault(words[-1].split("::")[-1], []).append((m[1], _body(text, m.end() - 1)))
    return index


def _virtual_call(message: str, index: dict[str, list[tuple[str, str]]]) -> tuple[str, str] | None:
    m = VIRTUAL.search(message)
    if m is None:
        return None
    cls, method, when = m[1], m[2], m[3]
    below, todo = [], [cls]
    while todo:  # every class below cls, grandchildren too
        for derived, body in index.get(todo.pop(), []):
            if derived not in (b for b, _ in below):
                below.append((derived, body))
                todo.append(derived)
    if not below:
        return "false-alarm", f"no class derives from {cls}: the call in its {when} runs {cls}::{method}, as intended"
    overriding = sorted(d for d, body in below if re.search(rf"\b{method}\s*\(", body))
    if overriding:
        return "unsure", f"{', '.join(overriding)} override {method}: the call in {cls}'s {when} never reaches them"
    names = ", ".join(sorted(d for d, _ in below))
    return "false-alarm", f"classes below {cls} ({names}) don't override {method}: the call runs {cls}::{method}"


def rule_drafts(run: dict, index: dict[str, list[tuple[str, str]]]) -> dict[Key, tuple[str, str]]:
    """(verdict, reason) per key the rules can settle; hits in files outside the checkout are skipped."""
    drafts: dict[Key, tuple[str, str]] = {}
    for k in hits(run):
        _, file, check, message = k
        if file.startswith("/"):
            continue
        if check in STYLE:
            drafts[k] = ("false-alarm", STYLE[check])
        elif check == VIRTUAL_CALL and (found := _virtual_call(message, index)):
            drafts[k] = found
    return drafts


def _entries_text(drafts: list[tuple[Key, int, str, str]], today: str) -> str:
    blocks = []
    for k, n, verdict, reason in drafts:
        lines = _key_lines(k)
        lines += [f"count = {n}", f"verdict = {json.dumps(verdict)}", f"reason = {json.dumps(reason)}"]
        lines += [f"who = {json.dumps(RULE)}", f"date = {json.dumps(today)}"]
        blocks.append("[[hit]]\n" + "\n".join(lines) + "\n")
    return "\n".join(blocks)


def append(path: Path, text: str) -> None:
    """Add entries to an audit file, never rewriting what is there."""
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    sep = "" if not old else ("\n" if old.endswith("\n") else "\n\n")
    path.write_text(old + sep + text, encoding="utf-8", newline="\n")


def rules(repo: Path, packages: list[str]) -> str:
    """Appends rule drafts for the hits of each package's last run that have no entry yet."""
    index = class_index(repo)
    added = 0
    for package in packages:
        run = read_run(repo, package)
        if run is None:
            continue
        path = audit_path(package)
        entries = load(path)
        found = hits(run)
        # as --stub: a draft for a carried hit would orphan the verdict it carries
        have = {x.key for x in entries} | set(match(entries, found).carried)
        new = [(k, found[k], v, why) for k, (v, why) in sorted(rule_drafts(run, index).items()) if k not in have]
        if new:
            append(path, _entries_text(new, date.today().isoformat()))
            added += len(new)
    return f"audit: {added} rule drafts added over {len(packages)} packages (who = {RULE!r}: confirm or change each)"


def hits(run: dict) -> Counter[Key]:
    """A last-run file's findings as keys with their copies; ValueError when it holds no findings."""
    return Counter(f.key for f in from_json(run))


def without_verdict(m: Match, found: Counter[Key]) -> int:
    """Hits, in copies, that still need Brent: unjudged, re-check, carried and draft."""
    return sum(m.unjudged.values()) + sum(found[k] for k in (*m.recheck, *m.carried, *m.drafts))


def done_reasons(run: dict, cases_result: dict | None, m: Match) -> list[str]:
    """Why the package is not done yet; [] = done (the spec's "Success, per package")."""
    if "failed_built" not in run or "release" not in run:
        return ["rerun the sweep: its last run predates the done-check"]
    reasons = []
    if run["failed_built"]:
        reasons.append(f"{len(run['failed_built'])} built files failed to compile")
    if cases_result is None:
        reasons.append("cases never run")
    elif not cases_result["ok"]:
        reasons.append(f"cases failed: {', '.join(cases_result['failed'])}")
    elif cases_result["release"] != run["release"]:
        reasons.append(f"cases ran on {cases_result['release']}, the sweep on {run['release']}")
    if n := without_verdict(m, hits(run)):
        reasons.append(f"{n} hits without a verdict")
    if m.orphans:
        reasons.append(f"{len(m.orphans)} verdicts match no hit")
    return reasons


def read_run(repo: Path, package: str) -> dict | None:
    """The package's last-run file, None when it never ran; RuntimeError when it can't be read."""
    path = sweep.last_run(sweep.baseline_path(repo, package))
    if not path.exists():
        return None
    try:
        run = json.loads(path.read_text(encoding="utf-8"))
        hits(run)
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise RuntimeError(f"last run unreadable ({path}): {e}") from None
    return run


def stub(repo: Path, package: str) -> str:
    run = read_run(repo, package)
    if run is None:
        raise RuntimeError(f"{package} has no sweep run yet: run csdebug sweep --package {package} first")
    path = audit_path(package)
    entries = load(path)
    found = hits(run)
    # a carried hit keeps its old entry until Brent edits the message: a stub for it would orphan that verdict
    have = {x.key for x in entries} | set(match(entries, found).carried)
    missing = [(k, n) for k, n in sorted(found.items()) if k not in have]
    if missing:
        append(path, stub_text(missing, date.today().isoformat()))
    return f"audit: {len(missing)} entries to fill in added to {path}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug audit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--stub", metavar="PACKAGE", help="add empty entries for unjudged hits")
    mode.add_argument("--rules", metavar="PACKAGE", nargs="*", help="add rule drafts (no package: every package)")
    args = parser.parse_args(argv)
    try:
        repo = Path.cwd()
        check_checkout(repo)
        if args.stub:
            print(stub(repo, args.stub.strip("/")))
        else:
            print(rules(repo, [p.strip("/") for p in args.rules] or sweep.packages(repo)))
    except RuntimeError as e:
        print(f"audit: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
