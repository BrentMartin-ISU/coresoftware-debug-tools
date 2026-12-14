"""One command for the tools: csdebug <sub> [ARGS ...] hands ARGS to that module's main and returns its exit code.

csdebug sweep --package offline/packages/trackreco    (in the coresoftware checkout, in WSL)
csdebug <sub> --help                                  (each sub's own options)
"""

import argparse
import importlib
import sys

# subcommand -> what it does; each is the module csdebug.<sub> with main(argv) -> int
SUBCOMMANDS = {
    "sweep": "the clang analyzer over a package of the checkout, against its baseline",
    "cases": "the rebuilt bug cases: what the sweep can and cannot see",
    "audit": "verdict entries for the hits of a package's last sweep run",
    "writeup": "the write-up from the last runs, the cases result and the audits",
    "scrub": "no private names and no run output in the given files",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    subs = parser.add_subparsers(dest="sub", required=True, metavar="SUB")
    for name, text in SUBCOMMANDS.items():
        subs.add_parser(name, help=text, add_help=False)  # --help goes on to the module's own parser
    args, rest = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    module = importlib.import_module(f"csdebug.{args.sub}")
    return module.main(rest)
