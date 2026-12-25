"""csdebug runtime: a chain run with its packages rebuilt with UBSan (cluster only).

    csdebug runtime --chain kfp [--package PKG ...] [-- MACRO ARGS ...]     (from the coresoftware checkout)
    csdebug runtime --cases                                                 (from any folder; see runtime/cases.py)

Order: the setup check (anything missing: one line each, exit 2) -> the chain file -> the mixed-header check -> the
canary and each package built into out/<checkout>/runtime/ubsan/install (this clone) -> the macro run with that install
first on the library and include paths, UBSan logging to out/<checkout>/runtime/runs/<time>/ -> a summary.
MACRO ARGS become the macro's arguments, joined with commas: `-- 100` runs Fun4All_HF.C(100); a string needs its
C++ quotes: `-- 100 '"my.list"'`.

Prints the run folder, grouped runtime findings (by package/module), quieted noise counts, each package's status, and
the MIXED/canary/exit reason. Exit 0: the run finished, the canary reported and every package's checked
build was the one loaded. It does not mean every package's code ran: one "loaded, no module seen running", or
headers only, gives 0 too, so read the statuses. 1: it ran but something above failed or was not proven (a release
copy, a library not loaded, an unknown status, the findings file could not be written); 2: it could not run.
"""

import argparse
import contextlib
import fcntl
import json
import os
import platform
import re
import signal
import subprocess
import sys
import time
import tomllib
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

from csdebug import settings, stack
from csdebug.clang_tidy import check_checkout
from csdebug.finding import to_json
from csdebug.runtime import build, layout, report, setup
from csdebug.sweep import packages as all_packages

LOG_CAP = 1 << 30  # bytes of UBSan logs read; past it the summary says so
NO_MODULE_SEEN = "loaded, no module seen running"  # not "never ran": Geant4 detectors run unseen inside PHG4Reco
CANARY_REPORT = re.compile(r"canary\.cc:\d+:\d+: runtime error")


def bounded(command: list[str], cwd: Path, env: Mapping[str, str], log: Path, timeout: int) -> int | None:
    """Run in its own session with the output in `log`; the exit code, or None when it ran past `timeout` (the whole
    process group is killed)."""
    with open(log, "w", encoding="utf-8") as out:
        p = subprocess.Popen(
            command, cwd=cwd, env=dict(env), stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            return p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            return None
        except BaseException:  # Ctrl-C reaches only us: stop the child too
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            raise


def refuse_whitespace(checkout: Path) -> None:
    """The checkout's path goes into the compiler flags and autotools, which split at spaces."""
    if any(c.isspace() for c in str(checkout.resolve())):
        raise ValueError(
            f"this checkout's path holds whitespace ({checkout.resolve()}): the compiler flags and autotools split "
            "paths at spaces, so move it"
        )


def roots_of(checkout: Path, packages: list[str]) -> report.Roots:
    """Where reports are placed: the installed headers of `packages`, each with its owner and its file in the checkout."""
    sources = {
        name: path.relative_to(checkout).as_posix()
        for package in packages
        for name, path in layout.installed_headers(checkout, package).items()
    }
    return report.Roots(str(checkout.resolve()), packages, layout.header_owners(checkout, packages), sources)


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


def ran_modules(stdout: str) -> dict[str, str] | None:
    """Module name -> C++ class, from CSDEBUG_RAN lines (only modules with time > 0); None when none were printed."""
    ran: dict[str, str] = {}
    for line in stdout.splitlines():
        parts = line.split(None, 2)  # a class name may hold spaces (a template)
        if parts[:1] == ["CSDEBUG_RAN"] and len(parts) == 3:  # a crash can cut the last line short
            ran[parts[1]] = parts[2]
    return ran or None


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


def header_hits(
    reports: list[report.Report], checked: list[str], roots: report.Roots, everywhere: report.Roots
) -> dict[str, str]:
    """For each unchecked package whose header a report is in, the checked package the report was placed in (the
    first). Every report is read, not the merged rows: group keeps one report's evidence per row. `roots` places a
    report as group does; `everywhere` lists every package of the checkout."""
    hits: dict[str, str] = {}
    checked_set = set(checked)
    for one in reports:
        package = report.place(one, roots)[3]
        if package is None or package not in checked_set:
            continue
        owner = report.package_of(one.file, everywhere)
        if owner is not None and owner not in checked_set:
            hits.setdefault(owner, package)
    return hits


def statuses(
    packages: list[str],
    libs: list[str] | None,
    ran: dict[str, str] | None,
    install: Path,
    libraries: dict[str, list[str]],
    classes: dict[str, str],
    reached: dict[str, str],
) -> dict[str, str]:
    """Per package: checked, checked (ran: unknown), loaded, no module seen running, release copy, not loaded or
    unknown; then each package only its headers were reached in: headers only."""
    result: dict[str, str] = {}
    ran_classes = set((ran or {}).values())
    for package in packages:
        names = libraries.get(package, [])
        if libs is None:
            result[package] = "unknown (no CSDEBUG_LIB lines: the macro ended early or lacks its csdebug block)"
            continue
        if not names:
            result[package] = "unknown (no libraries found in its Makefile.am)"
            continue
        places = [where_loaded(name, libs, install) for name in names]
        if any(place != "ours" and place != "not loaded" for place in places):
            result[package] = "release copy loaded"  # whatever the order: it must not hide behind a missing library
            continue
        if "not loaded" in places:
            result[package] = "not loaded"
            continue
        if ran is None:
            result[package] = "checked (ran: unknown)"
        elif any(cls for cls, owner in classes.items() if owner == package and cls in ran_classes):
            result[package] = "checked"
        elif not any(owner == package for owner in classes.values()):
            result[package] = "checked"  # library-only: no SubsysReco module to run
        else:
            result[package] = NO_MODULE_SEEN
    for package in sorted(reached):
        result[package] = f"headers only, via {reached[package]}"
    return result


def exit_code(package_statuses: dict[str, str], canary_ok: bool, returncode: int) -> int:
    """0 only when the canary reported, the macro ended well and every package's checked build was loaded (or it only
    has headers); a package with no module seen running is 0 too, its status says so."""
    proven = {"checked", "checked (ran: unknown)", NO_MODULE_SEEN}
    unproven = any(s not in proven and not s.startswith("headers only") for s in package_statuses.values())
    return 1 if unproven or not canary_ok or returncode != 0 else 0


def fallback_reports(stdout: str) -> list[report.Report]:
    """The assertion reports the handler wrote to stderr (root.log) because its log file failed; other lines of the
    log are not reports of ours."""
    return [r for r in report.parse_ubsan(stdout) if r.message.startswith(report.ASSERTION)]


def summary(
    rows: list[report.Row],
    package_statuses: dict[str, str],
    mixed: list[str],
    canary_ok: bool,
    returncode: int,
    quieted: Counter[str] | None = None,
    capped: bool = False,
) -> list[str]:
    """The run summary: mixed headers, rows grouped by package, quieted counts, statuses, and the exit reason."""
    lines: list[str] = []
    if mixed:
        more = " ..." if len(mixed) > 10 else ""
        lines.append(f"MIXED: {len(mixed)} headers differ from the release: {', '.join(mixed[:10])}{more}")
    errors = sum(row.count for row in rows)
    asserts = sum(row.count for row in rows if row.finding.check == "assert")
    if rows:
        by_package: dict[str | None, list[report.Row]] = {}
        for row in rows:
            by_package.setdefault(row.package, []).append(row)
        for package, group in by_package.items():
            label = package or "outside checked packages"
            lines.append(f"{label}:")
            for row in group:
                modules = f"  [{', '.join(row.modules)}]" if row.modules else ""
                suspect = "  (suspect: mixed headers)" if row.suspect else ""
                count = f"  x{row.count}" if row.count != 1 else ""
                others = [str(line) for line in row.lines if line != row.finding.line]
                also = f"  (also at line {', '.join(others)})" if others else ""
                where = f"{row.finding.file}:{row.finding.line}"
                lines.append(f"  {where}: {row.finding.message}{modules}{count}{also}{suspect}")
    lines.append(f"{errors} runtime errors in {len(rows)} findings")
    if asserts:
        lines.append(f"  {asserts} of them libstdc++ assertions (container bounds; one per call site)")
    if quieted:
        lines.append("quieted: " + ", ".join(f"{name}: {n}" for name, n in sorted(quieted.items())))
    lines.append(
        "canary: reported (the checks were active)" if canary_ok else "canary: MISSING: the checks were not active"
    )
    for package, status in package_statuses.items():
        lines.append(f"{package}: {status}")
    if returncode < 0:
        lines.append(f"crash (signal {-returncode}){': possibly a header mismatch' if mixed else ''}")
    elif returncode > 0:
        lines.append(f"the macro ended with exit code {returncode}")
    if capped:
        lines.append(f"logs past {LOG_CAP >> 20} MiB were not read")
    return lines


def read_logs(run_dir: Path) -> tuple[list[str], bool]:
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
    parser.add_argument("--chain", help="the chain to run: chains/<CHAIN>/chain.toml")
    parser.add_argument("--cases", action="store_true", help="run the rebuilt bug cases instead of a chain")
    parser.add_argument("--package", action="append", default=[], help="also rebuild this package (repeatable)")
    parser.add_argument("--jobs", type=int, default=8, help="make -j (default 8)")
    parser.add_argument("--timeout", type=int, default=6 * 3600, help="seconds the macro may run (default 6 h)")
    parser.add_argument("macro_args", nargs="*", help="after --: the macro's arguments")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    if bool(args.chain) == args.cases:
        print("runtime: give --chain or --cases, one of them", file=sys.stderr)
        return 2
    if args.cases and (args.package or args.macro_args):
        print("runtime: --cases takes no --package or macro arguments", file=sys.stderr)
        return 2
    try:
        config = settings.load_config()
    except (OSError, ValueError, tomllib.TOMLDecodeError) as e:
        print(f"runtime: config.local.toml: {e}", file=sys.stderr)
        return 2
    problems = setup.setup_problems(platform.system(), config)
    if problems:
        for problem in problems:
            print(f"runtime: {problem}", file=sys.stderr)
        return 2
    if args.cases:
        from csdebug.runtime import cases  # here, not at the top: cases imports this module

        return cases.run_cases()
    with contextlib.ExitStack() as held:
        checkout = Path.cwd()
        try:
            check_checkout(checkout)
            refuse_whitespace(checkout)
            release = stack.release()
            env = stack.stack_env(release)
            chain = setup.load_chain(args.chain, checkout)
            extra = [setup.package_path(checkout, p) for p in args.package]
            packages = list(chain.packages) + [p for p in dict.fromkeys(extra) if p not in chain.packages]
            for package in extra:
                if not (checkout / package / "Makefile.am").is_file():
                    raise ValueError(f"{package} has no Makefile.am in {checkout}")
            everywhere = all_packages(checkout)
            mixed = layout.differing_headers(checkout, packages, everywhere, Path(env["OFFLINE_MAIN"]) / "include")
            folder = build.pass_dir(checkout)
            held.enter_context(checkout_lock(folder))  # held through the build and the run
            print(f"runtime: {release}; building the canary and {len(packages)} packages in {folder}", flush=True)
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
        started = time.monotonic()
        try:
            run_dir.mkdir(parents=True)
            print(f"runtime: running {call} in {run_dir}", flush=True)
            code = bounded(
                ["root.exe", "-b", "-q", call],
                run_dir,
                run_env(env, folder / "install", run_dir, canary),
                run_dir / "root.log",
                args.timeout,
            )
            if code is None:  # it started: the summary still reads what it wrote
                print(f"runtime: the macro ran past --timeout {args.timeout} s and was stopped", file=sys.stderr)
            returncode = -9 if code is None else code
            stdout = (run_dir / "root.log").read_text(encoding="utf-8", errors="replace")
            ubsan, capped = read_logs(run_dir)
        except OSError as e:  # a full disk, no access, no root.exe: it could not run
            print(f"runtime: {e}", file=sys.stderr)
            return 2
        reports = fallback_reports(stdout)
        for text in ubsan:
            reports.extend(report.parse_ubsan(text))
        kept, quieted = report.quiet(reports)
        roots = roots_of(checkout, packages)
        rows = report.group(kept, roots, set(packages) if mixed else set())
        # every package, for a module whose base class is in an unchecked one; the checked first, to keep their own names
        classes = layout.module_classes(checkout, list(dict.fromkeys([*packages, *everywhere])))
        reached = header_hits(kept, packages, roots, roots_of(checkout, everywhere))
        libraries = {p: layout.libraries(checkout, p) for p in packages}
        package_statuses = statuses(
            packages, loaded_libs(stdout), ran_modules(stdout), folder / "install", libraries, classes, reached
        )
        canary_ok = any(CANARY_REPORT.search(text) for text in ubsan)
        lines = summary(rows, package_statuses, mixed, canary_ok, returncode, quieted=quieted, capped=capped)
        payload = to_json([row.finding for row in rows])
        payload["run"] = {
            "release": release,
            "statuses": package_statuses,
            "mixed": mixed,
            "canary": canary_ok,
            "capped": capped,  # the logs were cut: findings may be missing
            "returncode": returncode,
            "seconds": round(time.monotonic() - started, 3),
            "rows": [row.to_json() for row in rows],
        }
        print(f"runtime: {run_dir}")
        for line in lines:
            print(f"  {line}")
        try:
            (run_dir / "findings.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError as e:
            print(f"runtime: could not write findings.json: {e}", file=sys.stderr)
            return 1  # the run did run
        return exit_code(package_statuses, canary_ok, returncode)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
