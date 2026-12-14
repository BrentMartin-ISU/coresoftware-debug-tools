"""csdebug runtime: a chain run with its packages rebuilt with UBSan (cluster only).

    csdebug runtime --chain kfp [--package PKG ...] [-- MACRO ARGS ...]     (from the coresoftware checkout)

Order: the setup check (anything missing: one line each, exit 2) -> the chain file -> the mixed-header check -> the
canary and each package built into out/<checkout>/runtime/ubsan/install (this clone) -> the macro run with that install
first on the library and include paths, UBSan logging to out/<checkout>/runtime/runs/<time>/ -> a summary.
MACRO ARGS become the macro's arguments, joined with commas: `-- 100` runs Fun4All_HF.C(100); a string needs its
C++ quotes: `-- 100 '"my.list"'`.

This first version (milestone 1) prints counts, the canary and where each library came from; the report by package
and module comes next. Exit 0: the run finished, the canary reported and every listed library was ours; 1: it ran
but something above failed; 2: it could not run.
"""

import argparse
import contextlib
import fcntl
import os
import platform
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

from csdebug import settings, stack
from csdebug.clang_tidy import check_checkout
from csdebug.runtime import build, layout, setup
from csdebug.sweep import packages as all_packages

LOG_CAP = 1 << 30  # bytes of UBSan logs read; past it the summary says so
CANARY_REPORT = re.compile(r"canary\.cc:\d+:\d+: runtime error")


def run_env(env: Mapping[str, str], install: Path, run_dir: Path, canary: Path) -> dict[str, str]:
    """The stack's environment with the checked install first, UBSan logging to the run folder, and the canary."""
    out = dict(env)
    for name, value in (("LD_LIBRARY_PATH", f"{install}/lib"), ("ROOT_INCLUDE_PATH", f"{install}/include")):
        out[name] = value + (":" + env[name] if env.get(name) else "")
    out["UBSAN_OPTIONS"] = f"print_stacktrace=1:halt_on_error=0:log_path={run_dir}/ubsan"
    out["CSDEBUG_ASSERT_LOG"] = str(run_dir / build.ASSERT_LOG)
    out["CSDEBUG_CANARY"] = str(canary)
    return out


def loaded_libs(stdout: str) -> list[str] | None:
    """The CSDEBUG_LIB lines the macro's end block printed; None when there are none (it never got there)."""
    libs = [line.split(" ", 1)[1].strip() for line in stdout.splitlines() if line.startswith("CSDEBUG_LIB ")]
    return libs or None


def where_loaded(name: str, libs: list[str], install: Path) -> str:
    """Where library `name` (libtrack_reco) was loaded from: "ours", "release (<folder>)" or "not loaded"."""
    found = [lib for lib in libs if Path(lib).name.startswith(name + ".so")]
    ours = [lib for lib in found if Path(lib).is_relative_to(install)]
    theirs = [lib for lib in found if not Path(lib).is_relative_to(install)]
    if ours and theirs:
        return f"both (ours and release {Path(theirs[0]).parent}): not proven checked"
    if ours:
        return "ours"
    return f"release ({Path(theirs[0]).parent})" if theirs else "not loaded"


def first_summary(
    ubsan: list[str],
    stdout: str,
    libraries: dict[str, list[str]],
    install: Path,
    mixed: list[str],
    returncode: int,
) -> tuple[list[str], int]:
    """Milestone 1's summary lines and exit code, from the UBSan logs' text and the macro's output."""
    lines = []
    if mixed:
        more = " ..." if len(mixed) > 10 else ""
        lines.append(f"MIXED: {len(mixed)} headers differ from the release: {', '.join(mixed[:10])}{more}")
    errors = sum(text.count("runtime error:") for text in ubsan)
    asserts = sum(text.count("runtime error: libstdc++ assertion") for text in ubsan)
    canary = any(CANARY_REPORT.search(text) for text in ubsan)
    lines.append(f"{errors} runtime errors (the canary's included) in {len(ubsan)} log files")
    if asserts:
        lines.append(f"  {asserts} of them libstdc++ assertions (container bounds; one per call site)")
    lines.append(
        "canary: reported (the checks were active)" if canary else "canary: MISSING: the checks were not active"
    )
    bad = not canary
    libs = loaded_libs(stdout)
    for package, names in libraries.items():
        if libs is None:
            lines.append(f"{package}: unknown (no CSDEBUG_LIB lines: the macro ended early or lacks its csdebug block)")
            bad = True
            continue
        if not names:
            lines.append(f"{package}: unknown (no libraries found in its Makefile.am)")
            bad = True
            continue
        places = [(name, where_loaded(name, libs, install)) for name in names]
        lines.append(f"{package}: " + ", ".join(f"{name} {place}" for name, place in places))
        bad = bad or any(place != "ours" for _, place in places)
    if returncode < 0:
        mismatch = "; possibly a header mismatch (MIXED above)" if mixed else ""
        lines.append(f"the macro was killed by signal {-returncode}{mismatch}")
    elif returncode > 0:
        lines.append(f"the macro ended with exit code {returncode}")
    return lines, 1 if bad or returncode != 0 else 0


def _read_logs(run_dir: Path) -> tuple[list[str], bool]:
    texts, total = [], 0
    for path in sorted(run_dir.glob("ubsan.*")):
        if total >= LOG_CAP:
            return texts, True
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(LOG_CAP - total)
        total += len(text)
        texts.append(text)
    return texts, total >= LOG_CAP


@contextlib.contextmanager
def checkout_lock(folder: Path) -> Iterator[None]:
    """One run at a time per checkout: a second one would reset the install the first is about to run."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "lock", "w", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"another csdebug runtime is using {folder}; wait for it to finish") from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="csdebug runtime", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--chain", required=True, help="the chain to run: chains/<CHAIN>/chain.toml")
    parser.add_argument("--package", action="append", default=[], help="also rebuild this package (repeatable)")
    parser.add_argument("--jobs", type=int, default=8, help="make -j (default 8)")
    parser.add_argument("--timeout", type=int, default=6 * 3600, help="seconds the macro may run (default 6 h)")
    parser.add_argument("macro_args", nargs="*", help="after --: the macro's arguments")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    try:
        config = settings.load_config()
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"runtime: config.local.toml: {e}", file=sys.stderr)
        return 2
    problems = setup.setup_problems(platform.system(), config, os.environ)
    if problems:
        for problem in problems:
            print(f"runtime: {problem}", file=sys.stderr)
        return 2
    with contextlib.ExitStack() as held:
        checkout = Path.cwd()
        try:
            check_checkout(checkout)
            env = stack.stack_env(stack.release())
            chain = setup.load_chain(args.chain, checkout)
            packages = list(chain.packages) + [p for p in args.package if p not in chain.packages]
            for package in args.package:
                if not (checkout / package / "Makefile.am").is_file():
                    raise ValueError(f"{package} has no Makefile.am in {checkout}")
            mixed = layout.differing_headers(
                checkout, packages, all_packages(checkout), Path(env["OFFLINE_MAIN"]) / "include"
            )
            folder = build.pass_dir(checkout)
            held.enter_context(checkout_lock(folder))  # held through the build and the run
            print(f"runtime: building the canary and {len(packages)} packages in {folder}", flush=True)
            build.reset_install(folder)
            canary = build.build_canary(folder, env)
            build.build_assert_handler(folder, env)  # before the packages: they all link it
            for package in packages:
                print(f"runtime: building {package}", flush=True)
                build.build_package(checkout, package, folder, env, args.jobs)
        except (RuntimeError, ValueError, OSError, build.BuildError) as e:
            print(f"runtime: {e}", file=sys.stderr)
            return 2
        run_dir = folder.parent / "runs" / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        call = f"{chain.macro}({', '.join(args.macro_args)})"
        try:
            run_dir.mkdir(parents=True)
            print(f"runtime: running {call} in {run_dir}", flush=True)
            with open(run_dir / "root.log", "w", encoding="utf-8") as out:
                try:
                    returncode = subprocess.run(
                        ["root.exe", "-b", "-q", call],
                        cwd=run_dir,
                        env=run_env(env, folder / "install", run_dir, canary),
                        stdout=out,
                        stderr=subprocess.STDOUT,
                        timeout=args.timeout,
                    ).returncode
                except subprocess.TimeoutExpired:  # it started: the summary still reads what it wrote
                    print(f"runtime: the macro ran past --timeout {args.timeout} s and was stopped", file=sys.stderr)
                    returncode = -9
            stdout = (run_dir / "root.log").read_text(encoding="utf-8", errors="replace")
            ubsan, capped = _read_logs(run_dir)
        except OSError as e:  # a full disk, no access, no root.exe: it could not run
            print(f"runtime: {e}", file=sys.stderr)
            return 2
        libraries = {p: layout.libraries(checkout, p) for p in packages}
        lines, code = first_summary(ubsan, stdout, libraries, folder / "install", mixed, returncode)
        print(f"runtime: {run_dir}")
        for line in lines:
            print(f"  {line}")
        if capped:
            print(f"  logs past {LOG_CAP >> 20} MiB were not read")
        return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
