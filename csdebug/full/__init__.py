"""csdebug full: all of coresoftware built with the checks, unedited macros run on condor (cluster only).

csdebug full build RUNDIR    (what the build job runs: update the cache, snapshot it for the run)
csdebug full job SPEC.json    (what a condor job runs: one macro, its result.json in the spec's out folder)
"""

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug full", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subs = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    subs.add_parser("build", help="update the build cache for a run (condor)").add_argument("rundir", type=Path)
    subs.add_parser("job", help="run one macro from its spec (condor)").add_argument("spec", type=Path)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    if args.command == "build":
        from csdebug.full import cache

        return cache.build_all(args.rundir)
    from csdebug.full import job  # here: it needs Linux, and watch.py must import without it

    try:
        spec = job.JobSpec(**json.loads(args.spec.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError) as e:
        print(f"full job: cannot read the spec {args.spec}: {e}", file=sys.stderr)
        return 2
    return job.run_job(spec)
