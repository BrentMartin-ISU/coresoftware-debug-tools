"""Names for the stack frames UBSan printed as "(library+0xoffset)" only.

UBSan reads the list of loaded libraries once, at its first report. In a full run that is the canary's, before the
macro loads anything, so no frame in a library loaded later has a name or a line. The debug information is in the
libraries, and addr2line reads it once the macro has ended.
"""

import re
import subprocess
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

UNNAMED = re.compile(
    r"^(?P<head>\s*#\d+ 0x[0-9a-fA-F]+) +(?:in <null> )?(?P<module>\((?P<lib>/[^()\s]+)\+(?P<offset>0x[0-9a-fA-F]+)\)).*$",
    re.MULTILINE,
)
LINE = re.compile(r"^(/\S+:[1-9]\d*)(?: \(discriminator \d+\))?$")
SECONDS = 300  # for one library
AT_ONCE = 2  # the debug information of a large library takes gigabytes

Names = dict[int, list[tuple[str, str]]]  # address -> (function, "path:line" or ""), what is inlined there first


def _look_up(lib: str, addresses: set[int], env: Mapping[str, str]) -> Names:
    p = subprocess.run(
        ["addr2line", "-a", "-f", "-C", "-i", "-e", lib],
        input="".join(f"{a:#x}\n" for a in sorted(addresses)),
        capture_output=True,
        text=True,
        errors="replace",
        env=dict(env),
        timeout=SECONDS,
        check=False,
    )
    if p.returncode != 0:
        raise OSError(p.stderr.strip() or f"addr2line exit {p.returncode}")
    names: Names = {}
    found: list[tuple[str, str]] = []
    lines = iter(p.stdout.splitlines())
    for line in lines:
        if line.startswith("0x"):  # -a: the address, then two lines for each function there
            found = names.setdefault(int(line, 16), [])
        else:
            place = LINE.match(next(lines, ""))
            if line != "??":
                found.append((line, place[1] if place else ""))
    return names


def named(texts: list[str], env: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """The logs with every frame named that can be, and one line for each library that could not be read."""
    wanted: dict[str, set[int]] = {}
    for text in texts:
        for m in UNNAMED.finditer(text):
            wanted.setdefault(m["lib"], set()).add(_call(m))
    names: dict[str, Names] = {}
    problems = []
    with ThreadPoolExecutor(AT_ONCE) as pool:
        started = {lib: pool.submit(_look_up, lib, addresses, env) for lib, addresses in wanted.items()}
        for lib, one in started.items():
            try:
                names[lib] = one.result()
            except (OSError, ValueError, subprocess.TimeoutExpired) as e:
                problems.append(f"no line numbers for {Path(lib).name}: {e}")

    def rewrite(m: re.Match[str]) -> str:
        found = names.get(m["lib"], {}).get(_call(m))
        return "\n".join(f"{m['head']} in {f} {place or m['module']}" for f, place in found) if found else m[0]

    return [UNNAMED.sub(rewrite, text) for text in texts], problems


def _call(m: re.Match[str]) -> int:
    """One byte back: UBSan prints the return address, which may belong to the next line. The assertion handler has
    stepped back already; a call is at least two bytes long, so another step stays inside it."""
    return max(0, int(m["offset"], 16) - 1)
