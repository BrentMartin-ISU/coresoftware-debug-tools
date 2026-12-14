"""Builds for the runtime analyzer: each named package with its own autotools build plus the pass's check flags,
installed into the pass's folder in the cache (loaded ahead of the release at run time), and the canary.

One pass for now, ubsan: recoverable UBSan (it reports and goes on), with debug info and frame pointers so its stack
traces name functions. <cache>/<checkout>/runtime/ubsan/ holds build/<package>/, install/ and logs/<package>.log.
"""

import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from csdebug import compile_commands

PASS = "ubsan"
CXXFLAGS = "-fsanitize=undefined -fno-omit-frame-pointer -g -O1"
LDFLAGS = "-fsanitize=undefined"
CANARY_FILE = "canary.cc"
CANARY_LIB = "libcsdebug_canary.so"
STEP_TIMEOUT = 3 * 3600  # one configure, make or install step; a hung build stops here


class BuildError(Exception):
    """A build step failed; the message names the package and its log."""


def pass_dir(checkout: Path) -> Path:
    return compile_commands.out_dir(checkout) / "runtime" / PASS


def build_env(env: Mapping[str, str], install: Path) -> dict[str, str]:
    """The stack's environment with the pass's flags, and the install folder ahead of the release, so a checked
    package builds against the checked packages built before it."""
    out = dict(env)

    def first(name: str, value: str, sep: str = " ") -> None:
        out[name] = value + (sep + env[name] if env.get(name) else "")

    first("CXXFLAGS", CXXFLAGS)
    first("CFLAGS", CXXFLAGS)
    first("LDFLAGS", f"{LDFLAGS} -L{install}/lib")
    first("CPPFLAGS", f"-I{install}/include")
    first("LD_LIBRARY_PATH", f"{install}/lib", ":")
    first("PATH", f"{install}/bin", ":")
    return out


def _log_name(package: str) -> str:
    return package.replace("/", "_") + ".log"


def _steps(steps: list[list[str]], cwd: Path, env: Mapping[str, str], log: Path, what: str) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as out:
        for step in steps:
            out.write(f"$ {' '.join(step)}\n")
            out.flush()
            try:
                p = subprocess.run(
                    step, cwd=cwd, env=dict(env), stdout=out, stderr=subprocess.STDOUT, timeout=STEP_TIMEOUT
                )
            except subprocess.TimeoutExpired:
                raise BuildError(f"{what}: {step[0]} timed out after {STEP_TIMEOUT} s (log: {log})") from None
            if p.returncode != 0:
                raise BuildError(f"{what}: {Path(step[0]).name} failed (exit {p.returncode}; log: {log})")


def build_package(checkout: Path, package: str, folder: Path, env: Mapping[str, str], jobs: int) -> None:
    """autogen.sh --prefix=<install>, make, make install, in a fresh build/<package> folder."""
    install = folder / "install"
    work = folder / "build" / package.replace("/", "_")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    log = folder / "logs" / _log_name(package)
    log.unlink(missing_ok=True)
    steps = [
        [str(checkout / package / "autogen.sh"), f"--prefix={install}"],
        ["make", f"-j{jobs}"],
        ["make", "install"],
    ]
    _steps(steps, work, build_env(env, install), log, package)


def build_canary(folder: Path, env: Mapping[str, str]) -> Path:
    """The canary library, built with the pass's flags into install/lib."""
    out = folder / "install" / "lib" / CANARY_LIB
    out.parent.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parent / CANARY_FILE
    log = folder / "logs" / "canary.log"
    log.unlink(missing_ok=True)
    command = ["g++", "-shared", "-fPIC", *CXXFLAGS.split(), "-o", str(out), str(source), *LDFLAGS.split()]
    _steps([command], folder, env, log, "canary")
    return out
