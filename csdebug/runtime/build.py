"""Builds for the runtime analyzer: each named package with its own autotools build plus the pass's check flags,
installed into the pass's folder in the cache (loaded ahead of the release at run time), and the canary.

One pass for now, ubsan: recoverable UBSan (it reports and goes on), with debug info and frame pointers so its stack
traces name functions, plus recoverable libstdc++ assertions (csdebug_assert.h: container bounds, which UBSan can't
see through std::array and std::vector operator[]; logged by libcsdebug_assert, linked into every checked package).
<cache>/<checkout>/runtime/ubsan/ holds build/<package>/, install/, logs/<package>.log and sites/<package>.site.

The flags reach configure through a site file, not the environment: the stack's CONFIG_SITE sets CXXFLAGS and
LDFLAGS outright, overwriting the environment's, so the pass writes its own site file that reads the stack's and then
adds its flags: one per package, as some packages need more (EXEMPT) and two may build at once. Each installed library
is then checked for UBSan's handlers, so a build without the checks is refused instead of passing for checked (the
canary, built apart, can't tell).
"""

import os
import re
import shutil
import signal
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

from csdebug import compile_commands, settings
from csdebug.runtime import layout

PASS = "ubsan"  # noqa: S105 (the pass's name, not a password)
CXXFLAGS = "-fsanitize=undefined -fno-omit-frame-pointer -g -O1"
LDFLAGS = "-fsanitize=undefined"
CANARY_FILE = "canary.cc"
CANARY_LIB = "libcsdebug_canary.so"
WATCHER_FILE = "watcher.cc"
WATCHER_LIB = "libcsdebug_watcher.so"
ASSERT_HEADER = "csdebug_assert.h"
ASSERT_FILE = "assert_handler.cc"
ASSERT_LIB = "libcsdebug_assert.so"
ASSERT_LOG = "ubsan.assert"  # in the run folder, so the ubsan.* logs include it
SITE_DIR = "sites"  # in the pass folder: per package, the stack's site file plus the pass's flags
SHELL_TEXT = re.compile(r'["$`\\\n]')  # what a double-quoted path in a site file would not keep as text
STEP_TIMEOUT = 3 * 3600  # one configure, make or install step; a hung build stops here
# The canary's stack frame, with a function name: plain, or demangled inside its unnamed namespace
# ("(anonymous namespace)::csdebug_canary()"); on one line.
CANARY_FRAME = re.compile(r"#\d+ 0x[0-9a-f]+ in [^\n]*csdebug_canary[^\n]*canary\.cc:\d+")


class BuildError(Exception):
    """A build step failed; the message names the package and its log."""


class Exempt(NamedTuple):
    flags: str = ""  # added after the pass's
    no_code: bool = False  # nothing for the check to find in its library


EXEMPT = {
    # these two don't link a library the vptr check needs
    "offline/packages/trackbase_historic": Exempt(flags="-fno-sanitize=vptr"),
    "offline/packages/NodeDump": Exempt(flags="-fno-sanitize=vptr"),
    # its only source is empty
    "simulation/g4simulation/g4dst": Exempt(no_code=True),
}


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


def build_env(env: Mapping[str, str], install: Path, package: str = "") -> dict[str, str]:
    """The stack's environment with the pass's flags, and the install folder ahead of the release, so a checked
    package builds against the checked packages built before it. Every link gets the assertion handler (LIBS:
    configure's own test links too, so build_assert_handler runs before the first package). With a package, its
    exempt flags and its site file too; without one (a direct compile), neither."""
    out = dict(env)
    extra = EXEMPT.get(package, Exempt()).flags

    def first(name: str, value: str, sep: str = " ") -> None:
        out[name] = value + (sep + env[name] if env.get(name) else "")

    first("CXXFLAGS", f"{CXXFLAGS} {assert_flags()} {extra}".rstrip())
    first("CFLAGS", f"{CXXFLAGS} {extra}".rstrip())
    first("LDFLAGS", f"{LDFLAGS} -L{install}/lib")
    first("LIBS", "-lcsdebug_assert")
    first("CPPFLAGS", f"-I{install}/include")
    first("LD_LIBRARY_PATH", f"{install}/lib", ":")
    first("PATH", f"{install}/bin", ":")
    if package:
        out["CONFIG_SITE"] = str(site_path(install.parent, package))
    return out


def _flat(package: str) -> str:
    return package.replace("/", "_")


def site_path(folder: Path, package: str) -> Path:
    return folder / SITE_DIR / f"{_flat(package)}.site"


def site_text(stack_site: str | None, install: Path, extra: str = "") -> str:
    """A package's site file: the stack's (its -std=c++20 and --enable-new-dtags) first, then the pass's flags,
    which the stack's would otherwise overwrite."""
    lines = ["# csdebug runtime: the stack's site file, then the pass's flags (the stack's sets them outright)"]
    if stack_site:
        lines.append(f'test -r "{stack_site}" && . "{stack_site}"')
    cxx = f"{CXXFLAGS} {assert_flags()} {extra}".rstrip()
    c = f"{CXXFLAGS} {extra}".rstrip()
    lines += [
        f'CXXFLAGS="$CXXFLAGS {cxx}"',
        f'CFLAGS="$CFLAGS {c}"',
        f'LDFLAGS="$LDFLAGS {LDFLAGS} -L{install}/lib"',
    ]
    return "\n".join(lines) + "\n"


def write_site(folder: Path, env: Mapping[str, str], package: str) -> Path:
    """Write the package's site file into the pass folder, reading the stack's CONFIG_SITE from env (never one of
    ours)."""
    site = site_path(folder, package)
    stack_site = env.get("CONFIG_SITE")
    if stack_site and Path(stack_site).parent == site.parent:
        stack_site = None
    for path in (stack_site or "", str(folder / "install")):
        if SHELL_TEXT.search(path):
            raise BuildError(
                f"a site file is shell source: {path!r} has a character it would run, not keep ({SHELL_TEXT.pattern})"
            )
    site.parent.mkdir(parents=True, exist_ok=True)
    text = site_text(stack_site, folder / "install", EXEMPT.get(package, Exempt()).flags)
    site.write_text(text, encoding="utf-8")
    return site


def has_ubsan(nm_output: str) -> bool:
    """True when `nm -D` output names a UBSan handler: the library was compiled with the checks."""
    return "__ubsan_handle_" in nm_output


def built_with_ubsan(readelf_output: str) -> bool:
    """True when `readelf --debug-dump=info --dwarf-depth=1` shows GCC's record of -fsanitize=undefined on every C++
    source file of the library, and on at least one: for a library with no check to make, so no handler call."""
    producers = [line for line in readelf_output.splitlines() if "DW_AT_producer" in line and "GNU C++" in line]
    return bool(producers) and all("-fsanitize=undefined" in line for line in producers)


def check_instrumented(checkout: Path, package: str, install: Path, env: Mapping[str, str]) -> None:
    """Every library the package installs must call UBSan's handlers or, with no check to make, record the flag in its
    debug info; one that does neither was built without the checks. A no_code package's need only be installed."""
    no_code = EXEMPT.get(package, Exempt()).no_code
    for name in layout.libraries(checkout, package):
        lib = install / "lib" / f"{name}.so"
        if not lib.is_file():
            raise BuildError(f"{package}: {lib.name} was not installed")
        if no_code:
            continue
        nm = subprocess.run(["nm", "-D", str(lib)], env=dict(env), capture_output=True, text=True, timeout=300)
        if not has_ubsan(nm.stdout) and not _flags_recorded(lib, env):
            raise BuildError(f"{package}: {lib.name} has no UBSan checks: the pass's flags did not reach its build")


def _flags_recorded(lib: Path, env: Mapping[str, str]) -> bool:
    command = ["readelf", "--debug-dump=info", "--dwarf-depth=1", str(lib)]
    info = subprocess.run(command, env=dict(env), capture_output=True, text=True, timeout=300)
    return built_with_ubsan(info.stdout)


def _log_name(package: str) -> str:
    return _flat(package) + ".log"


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
            except BaseException:  # Ctrl-C reaches only us (the step has its own session): stop the step too
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
                raise
            if returncode != 0:
                raise BuildError(f"{what}: {Path(step[0]).name} failed (exit {returncode}; log: {log})")


def staged(stage: Path, install: Path) -> Path:
    """Where the install's files land under `make install DESTDIR=stage`: its absolute path, inside the stage."""
    install = install.absolute()
    return stage / install.relative_to(install.anchor)


def build_package(
    checkout: Path,
    package: str,
    folder: Path,
    env: Mapping[str, str],
    jobs: int,
    stage: Path | None = None,
) -> None:
    """autogen.sh --prefix=<install>, make, make install, in a fresh build/<package> folder; then the check that its
    libraries carry the UBSan checks. With a stage, the files go there (DESTDIR) and are checked there."""
    install = folder / "install"
    write_site(folder, env, package)
    work = folder / "build" / _flat(package)
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    log = folder / "logs" / _log_name(package)
    log.unlink(missing_ok=True)
    steps = [
        [str(checkout / package / "autogen.sh"), f"--prefix={install}"],
        ["make", f"-j{jobs}"],
        ["make", "install", *([f"DESTDIR={stage.absolute()}"] if stage else [])],
    ]
    _steps(steps, work, build_env(env, install, package), log, package)
    check_instrumented(checkout, package, staged(stage, install) if stage else install, env)


def build_canary(folder: Path, env: Mapping[str, str]) -> Path:
    """The canary library, built with the pass's flags into install/lib."""
    out = folder / "install" / "lib" / CANARY_LIB
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # g++ writes into an old file, which a snapshot's hard link shares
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
    out.unlink(missing_ok=True)  # as for the canary
    source = Path(__file__).resolve().parent / ASSERT_FILE
    log = folder / "logs" / "assert_handler.log"
    log.unlink(missing_ok=True)
    command = ["g++", "-shared", "-fPIC", *CXXFLAGS.split(), "-o", str(out), str(source), *LDFLAGS.split(), "-lubsan"]
    _steps([command], folder, env, log, "assertion handler")
    return out


def build_watcher(folder: Path, env: Mapping[str, str]) -> Path:
    """The watcher module's library, into install/lib, against the checked Fun4All there, else the release's."""
    out = folder / "install" / "lib" / WATCHER_LIB
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)  # as for the canary
    source = Path(__file__).resolve().parent / WATCHER_FILE
    log = folder / "logs" / "watcher.log"
    log.unlink(missing_ok=True)
    offline = env.get("OFFLINE_MAIN")
    if not offline:
        raise BuildError("watcher: OFFLINE_MAIN is not set (the stack's setup script sets it)")
    root = subprocess.run(["root-config", "--cflags"], env=dict(env), capture_output=True, text=True, timeout=300)
    if root.returncode != 0:
        raise BuildError(f"watcher: root-config failed (exit {root.returncode}): {root.stderr.strip()}")
    command = ["g++", "-shared", "-fPIC", *CXXFLAGS.split(), "-std=c++20"]
    command += [f"-I{folder}/install/include", f"-I{offline}/include", *root.stdout.split()]
    command += ["-o", str(out), str(source), *LDFLAGS.split()]
    command += [f"-L{folder}/install/lib", f"-L{offline}/lib", "-lfun4all", "-lSubsysReco", "-lphool"]
    _steps([command], folder, env, log, "watcher")
    return out
