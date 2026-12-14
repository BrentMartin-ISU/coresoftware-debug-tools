"""The one record every source writes: the sweep's static analysis now; the runtime analyzer, commit mining and
physics rules later, each without touching the rest.

A finding is where (file, line, col), what (check, message) and why (evidence), with the source that found it. Its key
groups repeats: (source, file, check, message with "line N"), so a finding whose line moved, or that repeats in one
file, is the same finding. Files hold {"version": 1, "findings": [...]} (to_json, from_json); the sweep's last-run
file adds its run's own fields beside them.
"""

import re
from dataclasses import dataclass

from csdebug.clang_tidy import Note

VERSION = 1
LINE_NUMBER = re.compile(r"\bline \d+")
FIELDS = ("source", "file", "line", "col", "check", "message", "evidence")

Key = tuple[str, str, str, str]  # (source, file, check, message with line numbers normalised)


@dataclass(frozen=True)
class Finding:
    source: str  # "static" now; later "runtime", "mining", "physics"
    file: str  # checkout-relative, or absolute outside the checkout (release headers)
    line: int
    col: int
    check: str  # the analyzer checks joined by ",", or a rule's name
    message: str
    evidence: tuple[tuple[Note, ...], ...]  # static: the analyzer's paths to the finding, each a run of notes

    @property
    def key(self) -> Key:
        return (self.source, self.file, self.check, LINE_NUMBER.sub("line N", self.message))


def to_json(findings: list[Finding]) -> dict:
    rows = [
        {
            "source": f.source,
            "file": f.file,
            "line": f.line,
            "col": f.col,
            "check": f.check,
            "message": f.message,
            "evidence": [
                [{"file": n.path, "line": n.line, "col": n.col, "message": n.message} for n in p] for p in f.evidence
            ],
        }
        for f in findings
    ]
    return {"version": VERSION, "findings": rows}


def _finding(raw: object) -> Finding:
    if not isinstance(raw, dict) or set(raw) != set(FIELDS):
        raise ValueError(f"a finding needs exactly {', '.join(FIELDS)}: {raw!r}")
    if not all(isinstance(raw[f], str) for f in ("source", "file", "check", "message")):
        raise ValueError(f"source, file, check and message must be text: {raw!r}")
    if not all(type(raw[f]) is int for f in ("line", "col")):
        raise ValueError(f"line and col must be whole numbers: {raw!r}")
    try:
        evidence = tuple(tuple(Note(n["file"], n["line"], n["col"], n["message"]) for n in p) for p in raw["evidence"])
    except (TypeError, KeyError) as e:
        raise ValueError(f"evidence must be lists of notes (file, line, col, message): {e}") from None
    return Finding(**{**raw, "evidence": evidence})


def from_json(data: object) -> list[Finding]:
    """The findings of a file's data; ValueError when it is not version 1 with a findings list."""
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("findings"), list):
        raise ValueError(f'not a findings file: needs "version": {VERSION} and a "findings" list')
    return [_finding(raw) for raw in data["findings"]]
