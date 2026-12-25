"""csdebug full: all of coresoftware built with the checks, unedited macros run on condor (cluster only).

csdebug full run [--changed] [--package P] [--macro M] [--release R] [--here] [--dry-run]
    (from the coresoftware checkout)
csdebug full build RUNDIR    (what the build job runs: update the cache, snapshot it for the run)
csdebug full job SPEC.json...    (what a condor job runs: macros, each with a result.json in its spec's out folder)
csdebug full report [RUN] [--final] [--stub]    (RUN: a run id, or a run folder's path; default the newest run)

run: the whole table, unless --changed (packages whose own files changed since the last full run), --package or
--macro (repeatable) narrow it. --here builds and runs the macros one after another on this node, nothing on condor,
and ends with the report; refused when that should take over an hour. --dry-run prints what would be built and run and
the expected time, and starts nothing. Exit 2: nothing was submitted, or with --here no macro was run; 1: with --here,
a macro has no result.

report: merges the run's results into report.md and findings.json in its run folder. It is final with --final, when
every submitted macro has a result, or after a --final one; only then is a macro without a result called lost.
--stub adds an empty audit entry for every finding without one. Exit 0: the report was written; 2: it was not.
"""

import argparse
from pathlib import Path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug full", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subs = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    running = subs.add_parser("run", help="build what is out of date and submit the macros to condor")
    which = running.add_mutually_exclusive_group()
    which.add_argument("--changed", action="store_true", help="only what changed packages ask for")
    which.add_argument("--package", action="append", default=[], help="only what this package asks for (repeatable)")
    which.add_argument("--macro", action="append", default=[], help="just this macro (repeatable)")
    running.add_argument("--release", help="the release to build against (default: the one built last)")
    running.add_argument("--here", action="store_true", help="run on this node instead of condor (up to an hour)")
    running.add_argument("--dry-run", action="store_true", help="submit or run nothing")
    subs.add_parser("build", help="update the build cache for a run (condor)").add_argument("rundir", type=Path)
    subs.add_parser("job", help="run macros from their specs (condor)").add_argument("specs", type=Path, nargs="+")
    reporting = subs.add_parser("report", help="merge a run's results into one report")
    reporting.add_argument("run", nargs="?", help="a run id or a run folder (default: the newest run)")
    reporting.add_argument("--final", action="store_true", help="the run is over: macros without a result are lost")
    reporting.add_argument("--stub", action="store_true", help="add empty audit entries for findings without one")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    if args.command == "run":
        from csdebug.full import submit

        return submit.main(args)
    if args.command == "report":
        from csdebug.full import report

        return report.main(args)
    if args.command == "build":
        from csdebug.full import cache

        return cache.build_all(args.rundir)
    from csdebug.full import job  # here: it needs Linux, and watch.py must import without it

    return job.run_jobs(args.specs)
