"""The input files of a run: found in the sPHENIX file catalog, or by name for raw data, and checked to be readable."""

import re
import subprocess
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from csdebug.full.table import Run

RAW = Path("/sphenix/lustre01/sphnxpro/physics")
NAME = re.compile(r"[A-Za-z0-9_]+")  # what may go into a query or a path
QUERY_SECONDS = 60
AT_ONCE = 8  # files checked


class InputError(ValueError):
    """No usable list of files; the message names the run and the type."""


def _raw(run: Run, detector: str, part: str) -> list[str]:
    """The detector's files of segment 0; with a part ("ebdc00_0") only those with it in their name."""
    names = f"*_{part}[-_]*" if part else "*"  # the "-" before the run number may be the one after the part
    found = (RAW / detector / "physics").glob(f"{names}{run.number:08d}-0000.*")
    return sorted(str(path) for path in found if f"-{run.number:08d}-0000." in path.name)


def _catalog(run: Run, wanted: str, tag: str, env: Mapping[str, str]) -> list[str]:
    """The files of segment 0 whose type is `wanted` or one of its parts (wanted_ebdc00_0), one copy of each."""
    parts = wanted.replace("_", r"\_")  # in LIKE a bare _ is any character
    query = (  # isql takes no parameters: find() lets only NAMEs through
        "select d.filename, f.full_file_path from datasets d left join files f on f.lfn=d.filename"  # noqa: S608
        f" where d.runnumber={run.number:d} and d.segment=0 and d.tag='{tag}'"
        rf" and (d.dsttype='{wanted}' or d.dsttype like '{parts}\_%');"
    )
    try:
        done = subprocess.run(
            ["isql", "FileCatalog_read", "-b", "-d|"],
            input=query + "\n",
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=QUERY_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise InputError(f"the catalog did not answer in {QUERY_SECONDS} s") from None
    except OSError as e:
        raise InputError(f"cannot run isql: {e}") from None
    if done.returncode != 0 or "[ISQL]ERROR" in done.stderr:  # it exits 0 for a query the server refuses
        raise InputError(f"isql failed (exit {done.returncode}): {' '.join((done.stdout + done.stderr).split())[:200]}")
    copies: dict[str, str] = {}
    for line in filter(None, map(str.strip, done.stdout.splitlines())):
        name, _, path = line.partition("|")
        if not path.startswith("/"):  # in the catalog, but no file is; or no row at all
            raise InputError(f"no path in the catalog's answer: {line[:200]}")
        copies[name] = min(path, copies.get(name, path))
    return sorted(copies.values())


def find(run: Run, wanted: str, env: Mapping[str, str], known: dict[str, list[str]]) -> list[str]:
    """The run's files of a type ("DST_CALO", "raw:GL1" or "raw:tpc/ebdc00_0"), from `known` when they are there, else
    added to it."""
    raw = wanted.startswith("raw:")
    name, slash, part = wanted.removeprefix("raw:").partition("/")
    tag = "" if raw else run.tags.get(wanted, "")
    key = f"{run.number} {wanted} {tag}".rstrip()
    if key in known:
        return known[key]
    try:
        if not NAME.fullmatch(name) or (slash and not (raw and NAME.fullmatch(part))):
            raise InputError("not a file type")
        if not raw and not NAME.fullmatch(tag):
            raise InputError(f"{tag!r} is not a production tag" if tag else "no production tag in the table")
        found = _raw(run, name, part) if raw else _catalog(run, wanted, tag, env)
        if not found:
            raise InputError("no files")
    except InputError as e:
        raise InputError(f"run {run.number}, {wanted}: {e}") from None
    known[key] = found
    return found


def _readable(path: str, seconds: float) -> bool:
    child = subprocess.Popen(["head", "-c", "1", "--", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        return child.communicate(timeout=seconds)[0] != b"" and child.returncode == 0
    except subprocess.TimeoutExpired:
        child.kill()  # and no wait: on a hung disk it doesn't die, and we would hang with it
        return False


def unreadable(paths: list[str], seconds: float = 10) -> list[str]:
    """Those without a first byte within the time limit. A child reads it, as a hung open() can't be interrupted."""
    with ThreadPoolExecutor(AT_ONCE) as pool:
        good = list(pool.map(lambda path: _readable(path, seconds), paths))
    return [path for path, ok in zip(paths, good, strict=True) if not ok]
