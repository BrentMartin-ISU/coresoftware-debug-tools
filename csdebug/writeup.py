"""The analyzer sweep's write-up: every package's state, the blind spots, and every hit with its path and verdict.

    csdebug writeup [--out PATH]    (in the coresoftware checkout, in WSL)

Reads the last-run file of every package of the checkout (sweep.py), the cases result (cases.py) and the audit files
(audit.py), and writes Markdown, by default to docs/sweep/write-up.md in dev-tools. Per package: the done-check, the
blind-spot count (0 hits never stands alone), the files not built or failed, then the hits: those needing a verdict
first, then real, unsure, then audit entries that match no hit. Hits in files outside the checkout (release
headers) go to an Outside coresoftware section at the end; every false alarm, drafted or confirmed, goes to
the False alarms section after it, per package, so the package sections hold only what needs a look. The home
folder is written as ~.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from csdebug import audit, cases, sweep
from csdebug.audit import Entry, Match
from csdebug.clang_tidy import Note, check_checkout
from csdebug.sweep import Key

OUT = Path(__file__).resolve().parent.parent / "docs" / "sweep" / "write-up.md"
VERDICT_ORDER = ("real", "unsure", "false-alarm")
FALSE_ALARM = "false-alarm"


def _cases_line(result: dict | None) -> str:
    if result is None:
        return "cases: never run (`csdebug cases`): what the sweep can see is unchecked"
    if not result["ok"]:
        return f"cases: FAILED on {result['release']} ({', '.join(result['failed'])}), {result.get('finished', '')}"
    return f"cases: ok on {result['release']}, {result.get('finished', '')}"


def _copies(run: dict) -> dict[Key, list[dict]]:
    """Each key's copies in the last run, in line order."""
    by_key: dict[Key, list[dict]] = {}
    for h in sorted(run["hits"], key=lambda h: (h["file"], h["line"], h["col"])):
        by_key.setdefault(next(iter(audit.hits({"hits": [h]}))), []).append(h)
    return by_key


def _hit_block(k: Key, copies: list[dict], state: str) -> list[str]:
    where = ", ".join(f"`{h['file']}:{h['line']}:{h['col']}`" for h in copies)
    rows = [f"- {where} `{k[1]}`: {k[2]}", f"  - {state}"]
    for h in copies:
        paths = [tuple(Note(n["file"], n["line"], n["col"], n["message"]) for n in p) for p in h["paths"]]
        if notes := sweep.note_lines(paths):
            rows += ["", "  ```", *(f"  {r}" for r in notes), "  ```", ""]
    return rows


def _judged(x: Entry) -> str:
    return f"{x.verdict}: {x.reason} ({x.who}, {x.date})"


def _end_block(name: str, items: list[tuple[Key, str]], copies: dict[Key, list[dict]]) -> list[str]:
    """A package's part of a section at the end of the write-up; [] when it has nothing there."""
    if not items:
        return []
    rows = [f"### {name}", ""]
    for k, state in sorted(items):
        rows += _hit_block(k, copies[k], state)
    return [*rows, ""]


def _package(
    name: str, run: dict, entries: list[Entry], result: dict | None, blind: int
) -> tuple[list[str], list, list[str], list[str]]:
    """The package's section, its summary row, and its parts of the Outside coresoftware and False alarms sections."""
    found = audit.hits(run)
    m: Match = audit.match(entries, found)
    reasons = audit.done_reasons(run, result, m)
    copies = _copies(run)
    rows = [f"## {name}", "", "done" if not reasons else f"not done: {'; '.join(reasons)}", ""]
    rows.append(f"{sum(found.values())} hits; {blind} blind spots (see Blind spots); run {run.get('finished', '?')}")
    if run["not_built"]:
        rows.append(f"not built: {', '.join(f'`{f}`' for f in run['not_built'])}")
    if run["failed"]:
        rows.append(f"failed to compile: {', '.join(f'`{f}`' for f in run['failed'])}")
    rows.append("")

    needs = (
        [(k, "no verdict yet") for k in m.unjudged if not k[0].startswith("/")]
        + [(k, f"needs re-check (count {x.count} → {n}): was {_judged(x)}") for k, (x, n) in m.recheck.items()]
        + [(k, f"carried (was: {x.message}): {_judged(x)}") for k, x in m.carried.items()]
        + [(k, f"draft by {x.who}: {_judged(x)}") for k, x in m.drafts.items() if x.verdict != FALSE_ALARM]
    )
    if needs:
        rows += ["### needs a verdict", ""]
        for k, state in sorted(needs):
            rows += _hit_block(k, copies[k], state)
        rows.append("")
    for verdict in VERDICT_ORDER[:-1]:
        mine = sorted((k, x) for k, x in m.judged.items() if x.verdict == verdict)
        if mine:
            rows += [f"### {verdict}", ""]
            for k, x in mine:
                rows += _hit_block(k, copies[k], _judged(x))
            rows.append("")
    if m.orphans:
        rows += ["### verdicts that match no hit", ""]
        rows += [f"- `{x.file}` `{x.check}`: {x.message} — {_judged(x) if x.verdict else 'empty'}" for x in m.orphans]
        rows.append("")
    false_alarms = sorted(
        [(k, f"draft by {x.who}: {_judged(x)}") for k, x in m.drafts.items() if x.verdict == FALSE_ALARM]
        + [(k, _judged(x)) for k, x in m.judged.items() if x.verdict == FALSE_ALARM]
    )
    outside = [(k, "outside coresoftware, waits for plan A") for k in m.unjudged if k[0].startswith("/")]
    count = Counter(x.verdict for x in m.judged.values())
    row = [len(run["files"]), len(run["failed_built"]) if "failed_built" in run else "?", len(run["not_built"])]
    drafted = Counter(x.verdict for x in m.drafts.values())
    cells = [f"{count[v]} + {drafted[v]} draft" if drafted[v] else count[v] for v in VERDICT_ORDER]
    row += [sum(found.values()), *cells, audit.without_verdict(m, found)]
    row.append(f"{'done' if not reasons else 'not done'}, {blind} blind spots")  # never a bare "0 hits, done"
    return rows, row, _end_block(name, outside, copies), _end_block(name, false_alarms, copies)


def render(
    packages: list[tuple[str, dict | None, list[Entry]]],
    cases_result: dict | None,
    blind: list[tuple[str, str]],
    home: str,
) -> str:
    """The write-up. A package's run is None when it never ran, or {"unreadable": why}."""
    rows = ["# clang-analyzer sweep", "", _cases_line(cases_result), "", "## Blind spots", ""]
    rows += ["What the sweep cannot see (the rebuilt-bug cases it misses, `csdebug/cases/expected.toml`):", ""]
    rows += ["| case | why the sweep misses it |", "|---|---|", *(f"| {c} | {why} |" for c, why in blind), ""]
    head = "| package | files | built failures | not built | hits | real | unsure | false-alarm | without verdict | |"
    table, sections, outside, false_alarms, never = [head, "|---" * 10 + "|"], [], [], [], 0
    for name, run, entries in packages:
        if run is None:
            never += 1
        elif "unreadable" in run:
            table.append(f"| {name} | {run['unreadable']} |" + " |" * 8)
        else:
            section, row, out, fa = _package(name, run, entries, cases_result, len(blind))
            outside += out
            false_alarms += fa
            table.append(f"| {name} | " + " | ".join(str(v) for v in row) + " |")
            sections += section
    rows += ["## Packages", "", *table, "", f"{never} packages never run", "", *sections]
    rows += ["## Outside coresoftware", "", "Hits in release headers, per package: no verdict until plan A.", ""]
    rows += outside
    rows += [
        "## False alarms",
        "",
        "Drafted and confirmed false alarms, per package (drafts still need a verdict).",
        "",
    ]
    rows += false_alarms
    text = "\n".join(rows).rstrip("\n") + "\n"
    return text.replace(home.rstrip("/") + "/", "~/") if home else text


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug writeup", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", type=Path, default=OUT, help=f"where to write (default {OUT})")
    args = parser.parse_args(argv)
    try:
        repo = Path.cwd()
        check_checkout(repo)
        packages = []
        for name in sweep.packages(repo):
            try:
                run = audit.read_run(repo, name)
            except RuntimeError as e:
                run = {"unreadable": str(e)}
            packages.append((name, run, audit.load(audit.audit_path(name))))
        blind = [(c, e["reason"]) for c, e in sorted(cases.load_expected().items()) if e.get("flagged") is False]
        text = render(packages, cases.read_result(), blind, str(Path.home()))
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    except (RuntimeError, OSError) as e:
        print(f"writeup: {e}", file=sys.stderr)
        return 2
    done = sum(r is not None and "unreadable" not in r for _, r, _ in packages)
    print(f"writeup: {done} packages with a run, {len(packages) - done} without, written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
