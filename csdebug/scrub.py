"""Nothing private and no run output in what is committed (the repository is public).

    csdebug scrub FILE ...      (the pre-commit hook passes the staged files; CI passes `git ls-files`)

Blocks: files of a kind that carries run output; generic shapes of access details (a URL with a port, an ssh key file
name); this machine's user folder, user and computer name; PRIVATE_PATTERNS from config.local.toml (never written in
the repository). Allowed: the CVMFS repository path and release names. Messages never repeat the private text.
"""

import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from csdebug import settings

OUTPUT_KINDS = (
    (re.compile(r"\.root$"), "a ROOT file"),
    (re.compile(r"\.log$"), "a log"),
    (re.compile(r"\.last\.json$"), "a sweep last-run file"),
    (re.compile(r"(^|/)[\w.-]+__[\w.-]+\.json$"), "a sweep baseline"),
    (re.compile(r"^docs/sweep/"), "the write-up"),
)
GENERIC = (
    (re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@'\"]+:\d{2,5}\b"), "a URL with a port"),
    (re.compile(r"\bid_(rsa|dsa|ecdsa|ed25519)\b"), "an ssh key file name"),
)


def machine_patterns(env: Mapping[str, str], cwd: str | None = None) -> list[str]:
    """This machine's user folder (Windows, Linux, and /mnt/c/Users/<name>), user and computer name."""
    names = {Path(env.get("USERPROFILE") or env.get("HOME") or "").name}
    if m := re.search(r"[/\\]Users[/\\]([^/\\]+)", cwd or ""):
        names.add(m[1])
    patterns = [r"[Uu]sers[/\\]+" + re.escape(n) for n in sorted(names) if n]
    for user in {env.get("USERNAME", ""), env.get("USER", "")} - {""}:
        patterns.append("/home/" + re.escape(user) + r"""([/"' ]|$)""")
    if env.get("COMPUTERNAME"):
        patterns.append(re.escape(env["COMPUTERNAME"]))
    return patterns


def scrub(files: dict[str, bytes], patterns: list[str]) -> list[str]:
    """One message per problem, "<path>: <why>" or "<path>:<line>: <why>"."""
    private = [re.compile(p) for p in patterns if p]
    problems = []
    for name, content in sorted(files.items()):
        path = name.replace("\\", "/")
        kind = next((why for rx, why in OUTPUT_KINDS if rx.search(path)), None)
        if kind:
            problems.append(f"{path}: {kind} is never committed")
            continue
        for number, line in enumerate(content.decode("utf-8", errors="ignore").splitlines(), 1):
            for rx, why in GENERIC:
                if rx.search(line):
                    problems.append(f"{path}:{number}: {why}")
            if any(rx.search(line) for rx in private):
                problems.append(f"{path}:{number}: a private name (this machine, or PRIVATE_PATTERNS)")
    return problems


def main(argv: list[str]) -> int:
    patterns = machine_patterns(os.environ, os.getcwd())
    try:
        patterns.append(settings.load_config()["PRIVATE_PATTERNS"])
    except ValueError as e:  # a bad config.local.toml: refuse, never scrub without the private patterns
        print(f"scrub: {e}", file=sys.stderr)
        return 2
    files = {f: Path(f).read_bytes() for f in argv if Path(f).is_file()}
    problems = scrub(files, patterns)
    for p in problems:
        print(f"scrub: {p}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
