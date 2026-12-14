"""Builds for the runtime analyzer: each named package with its own autotools build plus the pass's check flags,
installed into the pass's folder in the cache (loaded ahead of the release at run time), and the canary.

One pass for now, ubsan: recoverable UBSan (it reports and goes on), with debug info and frame pointers so its stack
traces name functions, plus recoverable libstdc++ assertions (csdebug_assert.h: container bounds, which UBSan can't
see through std::array and std::vector operator[]; logged by libcsdebug_assert, linked into every checked package).
<cache>/<checkout>/runtime/ubsan/ holds build/<package>/, install/ and logs/<package>.log.
"""

import os
import re
import shutil
import signal
import subprocess
from collections.abc import Mapping
from pathlib import Path

from csdebug import compile_commands, settings

PASS = "ubsan"
CXXFLAGS = "-fsanitize=undefined -fno-omit-frame-pointer -g -O1"
LDFLAGS = "-fsanitize=undefined"
CANARY_FILE = "canary.cc"
CANARY_LIB = "libcsdebug_canary.so"
ASSERT_HEADER = "csdebug_assert.h"
ASSERT_FILE = "assert_handler.cc"
ASSERT_LIB = "libcsdebug_assert.so"
ASSERT_LOG = "ubsan.assert"  # in the run folder, so the ubsan.* logs include it
STEP_TIMEOUT = 3 * 3600  # one configure, make or install step; a hung build stops here
# The canary's stack frame, with a function name: plain, or demangled inside its unnamed namespace
# ("(anonymous namespace)::csdebug_canary()"); on one line.
CANARY_FRAME = re.compile(r"#\d+ 0x[0-9a-f]+ in [^\n]*csdebug_canary[^\n]*canary\.cc:\d+")


class BuildError(Exception):
    """A build step failed; the message names the package and its log."""


def pass_dir(checkout: Path) -> Path:
    """The clone's out/ (gitignored), not ~/.cache: the cluster's home quota is too small for the builds and runs."""
    return settings.ROOT / "out" / compile_commands.out_dir(checkout).name / "runtime" / PASS


def reset_install(folder: Path) -> None:
    """A fresh install/ for this run: a package an earlier run built (an extra --package) must not stay ahead of
    the release."""
    shutil.rmtree(folder / "install", ignore_errors=True)
    (folder / "install").mkdir(parents=True)


def assert_flags() -> str:
    """C++ only: libstdc++'s assertions on, made recoverable by the force-included header."""
    return f"-D_GLIBCXX_ASSERTIONS -include {Path(__file__).resolve().parent / ASSERT_HEADER}"


def build_env(env: Mapping[str, str], install: Path) -> dict[str, str]:
    """The stack's environment with the pass's flags, and the install folder ahead of the release, so a checked
    package builds against the checked packages built before it. Every link gets the assertion handler (LIBS:
    configure's own test links too, so build_assert_handler runs before the first package)."""
    out = dict(env)

    def first(name: str, value: str, sep: str = " ") -> None:
        out[name] = value + (sep + env[name] if env.get(name) else "")

    first("CXXFLAGS", f"{CXXFLAGS} {assert_flags()}")
    first("CFLAGS", CXXFLAGS)
    first("LDFLAGS", f"{LDFLAGS} -L{install}/lib")
    first("LIBS", "-lcsdebug_assert")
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
            # its own process group, so a timeout stops make's children too, not only make
            p = subprocess.Popen(
                step, cwd=cwd, env=dict(env), stdout=out, stderr=subprocess.STDOUT, start_new_session=True
            )
            try:
                returncode = p.wait(timeout=STEP_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                raise BuildError(f"{what}: {step[0]} timed out after {STEP_TIMEOUT} s (log: {log})") from None
            if returncode != 0:
                raise BuildError(f"{what}: {Path(step[0]).name} failed (exit {returncode}; log: {log})")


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


def build_assert_handler(folder: Path, env: Mapping[str, str]) -> Path:
    """The assertion handler library, into install/lib. -lubsan: it calls UBSan's symbolizer, and a shared library
    doesn't get the runtime from -fsanitize=undefined alone."""
    out = folder / "install" / "lib" / ASSERT_LIB
    out.parent.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parent / ASSERT_FILE
    log = folder / "logs" / "assert_handler.log"
    log.unlink(missing_ok=True)
    command = ["g++", "-shared", "-fPIC", *CXXFLAGS.split(), "-o", str(out), str(source), *LDFLAGS.split(), "-lubsan"]
    _steps([command], folder, env, log, "assertion handler")
    return out
